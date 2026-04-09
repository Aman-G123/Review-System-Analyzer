from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_cors import CORS
from transformers import pipeline
from wordcloud import WordCloud
import matplotlib
matplotlib.use('Agg')  # Use non-GUI backend for matplotlib
import matplotlib.pyplot as plt
import os
import tempfile
import re
import pandas as pd
import time
import uuid
import requests
import json
import pickle
import base64
from urllib.parse import urlparse
from werkzeug.utils import secure_filename
from typing import Any, Dict, List, Optional
from scraper import (
    scrape_reviews,
    DEFAULT_PAGE_LIMIT,
    MIN_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    STRATEGY_SELENIUM,
    STRATEGY_BASIC,
    resolve_scraper_strategy,
)                                     

app = Flask(__name__, template_folder='frontend', static_folder='frontend')
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB max file size
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['RESULTS_FOLDER'] = 'temp_results'  # For storing temporary result data
app.config['SECRET_KEY'] = 'your-secret-key-for-sessions'  # Add secret key for sessions

CORS(app, resources={r"/api/*": {"origins": "*"}}, supports_credentials=True)

# AI Summarizer Configuration  
OPENROUTER_API_KEY = os.getenv('OPENROUTER_API_KEY', '')  # Replace with your valid OpenRouter API key
PERPLEXITY_API_KEY = os.getenv('PERPLEXITY_API_KEY', '')  # Set your Perplexity API key

# Available AI models configuration
AI_MODELS = {
    'deepseek': {
        'name': 'DeepSeek (Chat V3.1 Free)',
        'model': 'deepseek/deepseek-chat-v3.1:free',
        'endpoint': 'https://openrouter.ai/api/v1/chat/completions',
        'icon': '🔍'
    },
    'perplexity': {
        'name': 'Perplexity (Sonar)',
        'model': 'sonar',
        'endpoint': 'https://api.perplexity.ai/chat/completions',
        'icon': '🔍'
    },
    'local': {
        'name': 'Local Analysis',
        'model': 'local',
        'endpoint': None,
        'icon': '📋'
    }
}

# Create upload and results folders if they don't exist
if not os.path.exists(app.config['UPLOAD_FOLDER']):
    os.makedirs(app.config['UPLOAD_FOLDER'])

if not os.path.exists(app.config['RESULTS_FOLDER']):
    os.makedirs(app.config['RESULTS_FOLDER'])

SUMMARY_CACHE = {}
SUMMARY_CACHE_TTL = 15 * 60  # 15 minutes
SCRAPE_CACHE = {}
SCRAPE_CACHE_TTL = 15 * 60  # 15 minutes
RESULT_METADATA = {}
RESULT_METADATA_TTL = 24 * 60 * 60  # 24 hours

DEFAULT_QUICK_SUMMARY_REVIEWS = 50
MIN_QUICK_SUMMARY_REVIEWS = 10
MAX_QUICK_SUMMARY_REVIEWS = 100
DEFAULT_DASHBOARD_REVIEWS = 150
MIN_DASHBOARD_REVIEWS = 30
MAX_DASHBOARD_REVIEWS = 400
DEFAULT_SCRAPE_PAGES = DEFAULT_PAGE_LIMIT
MIN_SCRAPE_PAGES = MIN_PAGE_LIMIT
MAX_SCRAPE_PAGES = MAX_PAGE_LIMIT
DEFAULT_SCRAPER_STRATEGY = STRATEGY_SELENIUM
SCRAPER_STRATEGIES = [
    {"id": STRATEGY_SELENIUM, "label": "Selenium (deeper, slower)"},
    {"id": STRATEGY_BASIC, "label": "Basic (faster, limited)"},
]
SCRAPER_STRATEGY_LABELS = {
    STRATEGY_SELENIUM: "Selenium (deeper, slower)",
    STRATEGY_BASIC: "Basic (faster, limited)",
}

# Helper functions for result storage
def save_result_data(result_id, reviews, sentiments, details=None):
    """Save large result data to file instead of session"""
    try:
        result_file = os.path.join(app.config['RESULTS_FOLDER'], f'{result_id}.pkl')
        data = {
            'reviews': reviews,
            'sentiments': sentiments,
            'details': details,
            'timestamp': time.time()
        }
        with open(result_file, 'wb') as f:
            pickle.dump(data, f)
        return True
    except Exception as e:
        print(f"❌ Failed to save result data: {e}")
        return False

def load_result_data(result_id):
    """Load result data from file"""
    try:
        result_file = os.path.join(app.config['RESULTS_FOLDER'], f'{result_id}.pkl')
        if os.path.exists(result_file):
            with open(result_file, 'rb') as f:
                data = pickle.load(f)
            
            # Check if file is older than 24 hours (cleanup old files)
            if time.time() - data.get('timestamp', 0) > 86400:  # 24 hours
                os.remove(result_file)
                return None
                
            return data
    except Exception as e:
        print(f"❌ Failed to load result data: {e}")
    return None

def cleanup_old_results():
    """Clean up result files older than 24 hours"""
    try:
        if os.path.exists(app.config['RESULTS_FOLDER']):
            for filename in os.listdir(app.config['RESULTS_FOLDER']):
                if filename.endswith('.pkl'):
                    filepath = os.path.join(app.config['RESULTS_FOLDER'], filename)
                    if os.path.getctime(filepath) < time.time() - 86400:  # 24 hours
                        os.remove(filepath)
    except Exception as e:
        print(f"⚠️ Failed to cleanup old results: {e}")

    prune_result_metadata()
    prune_summary_cache()
    prune_scrape_cache()

def prune_result_metadata():
    """Prune in-memory result metadata older than the TTL"""
    try:
        cutoff = time.time() - RESULT_METADATA_TTL
        expired_ids = [result_id for result_id, meta in RESULT_METADATA.items()
                       if meta.get('timestamp', 0) < cutoff]
        for result_id in expired_ids:
            RESULT_METADATA.pop(result_id, None)
    except Exception as e:
        print(f"⚠️ Failed to prune result metadata: {e}")

def prune_summary_cache():
    """Remove stale entries from the quick summary cache"""
    try:
        cutoff = time.time() - SUMMARY_CACHE_TTL
        expired_keys = [key for key, entry in SUMMARY_CACHE.items()
                        if entry.get('timestamp', 0) < cutoff]
        for key in expired_keys:
            SUMMARY_CACHE.pop(key, None)
    except Exception as e:
        print(f"⚠️ Failed to prune summary cache: {e}")


def prune_scrape_cache():
    """Remove stale scrape payloads to avoid unnecessary re-scraping."""
    try:
        cutoff = time.time() - SCRAPE_CACHE_TTL
        expired_keys = [key for key, entry in SCRAPE_CACHE.items()
                        if entry.get('timestamp', 0) < cutoff]
        for key in expired_keys:
            SCRAPE_CACHE.pop(key, None)
    except Exception as e:
        print(f"⚠️ Failed to prune scrape cache: {e}")

def normalize_product_url(url):
    if not url:
        return None
    candidate = url.strip()
    if not candidate:
        return None

    parsed = urlparse(candidate)
    if not parsed.scheme:
        candidate = f"https://{candidate}"
        parsed = urlparse(candidate)

    if parsed.scheme not in {"http", "https"}:
        return None

    if not parsed.netloc:
        return None

    return candidate

def is_supported_product_url(url):
    try:
        parsed = urlparse(url)
        hostname = (parsed.hostname or '').lower()
        return 'amazon.' in hostname or 'flipkart.' in hostname
    except Exception:
        return False

def encode_product_id(url):
    encoded = base64.urlsafe_b64encode(url.encode('utf-8')).decode('utf-8')
    return encoded.rstrip('=')

def decode_product_id(token):
    padding = '=' * (-len(token) % 4)
    return base64.urlsafe_b64decode(f"{token}{padding}").decode('utf-8')

def truncate_review(review, max_chars=400):
    """Truncate review text to mitigate model token limits"""
    if len(review) <= max_chars:
        return review

    truncated = review[:max_chars]
    sentence_endings = [truncated.rfind('.'), truncated.rfind('!'), truncated.rfind('?')]
    last_sentence_end = max(sentence_endings)

    if last_sentence_end > max_chars * 0.7:
        return truncated[:last_sentence_end + 1]

    return truncated + "..."

def filter_and_prepare_reviews(raw_reviews, max_reviews=None, review_details=None):
    """Filter invalid reviews and prepare cleaned/truncated copies"""
    processed: List[str] = []
    cleaned: List[str] = []
    aligned_details: List[Optional[Dict[str, Any]]] = []

    details_provided = isinstance(review_details, (list, tuple)) and len(review_details) > 0

    for index, review in enumerate(raw_reviews):
        if review is None:
            continue

        if isinstance(review, dict):
            text = str(review.get('body', '')).strip()
        else:
            text = str(review).strip()

        if len(text) < 10:
            continue

        processed.append(text)

        if details_provided:
            detail = review_details[index] if index < len(review_details) else None
            aligned_details.append(detail)

    if max_reviews:
        processed = processed[:max_reviews]
        if details_provided:
            aligned_details = aligned_details[:max_reviews]

    for review in processed:
        cleaned_text = re.sub(r'[^\w\s]', '', review).strip()
        cleaned.append(truncate_review(cleaned_text))

    if not details_provided:
        aligned_details = []

    return processed, cleaned, aligned_details


def build_review_items(
    reviews: List[str],
    sentiments: List[str],
    details: Optional[List[Optional[Dict[str, Any]]]] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    details = details or []

    for index, (review, sentiment) in enumerate(zip(reviews, sentiments)):
        if limit is not None and index >= limit:
            break

        detail = details[index] if index < len(details) else None
        comment = review
        if detail and detail.get('body'):
            comment = detail['body']

        items.append({
            'comment': comment,
            'sentiment': sentiment,
            'title': detail.get('title') if detail else None,
            'rating': detail.get('rating') if detail else None,
            'rating_text': detail.get('rating_text') if detail else None,
            'author': detail.get('author') if detail else None,
            'date': detail.get('date') if detail else None,
            'verified_purchase': detail.get('verified_purchase') if detail else False,
            'helpful_votes': detail.get('helpful_votes') if detail else None,
            'source': detail.get('source') if detail else None,
            'permalink': detail.get('permalink') if detail else None,
            'variant': detail.get('variant') if detail else None,
            'images': detail.get('images') if detail else [],
        })

    return items

def run_sentiment_pipeline_batch(reviews, batch_size=50):
    if sentiment_pipeline is None:
        raise RuntimeError("Sentiment analysis model not loaded.")

    results = []
    for i in range(0, len(reviews), batch_size):
        batch = reviews[i:i + batch_size]
        try:
            batch_results = sentiment_pipeline(batch, truncation=True, max_length=512)
        except Exception as batch_error:
            print(f"⚠️ Batch processing failed ({batch_error}). Falling back to single review processing.")
            batch_results = []
            for review in batch:
                try:
                    single = sentiment_pipeline(review, truncation=True, max_length=512)
                    batch_results.append(single[0] if isinstance(single, list) else single)
                except Exception as single_error:
                    print(f"❌ Failed to process review (length: {len(review)}): {single_error}")
                    batch_results.append({"label": "NEGATIVE", "score": 0.5})

        for review_text, analysis in zip(batch, batch_results):
            label = str(analysis.get('label', 'NEGATIVE')).upper()
            score = float(analysis.get('score', 0))
            results.append({
                'text': review_text,
                'label': label,
                'score': score
            })

    return results

def aggregate_sentiment_counts(results, neutral_threshold=0.55):
    counts = {'POSITIVE': 0, 'NEGATIVE': 0, 'NEUTRAL': 0}
    final_labels = []
    detailed = []

    for item in results:
        score = item.get('score', 0)
        label = item.get('label', 'NEGATIVE')
        final_label = 'NEUTRAL' if score < neutral_threshold else label
        counts[final_label] += 1
        final_labels.append(final_label)
        detailed.append({**item, 'final_label': final_label})

    return final_labels, counts, detailed

def determine_overall_sentiment(counts):
    ordered = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    top_label, top_value = ordered[0]
    if len({value for value in counts.values() if value == top_value}) > 1:
        # On ties prefer Neutral, otherwise Positive > Negative
        if counts['NEUTRAL'] == top_value:
            return 'Neutral'
        if counts['POSITIVE'] == counts['NEGATIVE'] == top_value:
            return 'Neutral'
        if counts['POSITIVE'] == top_value:
            return 'Positive'
        if counts['NEGATIVE'] == top_value:
            return 'Negative'

    return {'POSITIVE': 'Positive', 'NEGATIVE': 'Negative', 'NEUTRAL': 'Neutral'}[top_label]

def select_sample_reviews(detailed_results, limit=5):
    buckets = {'POSITIVE': [], 'NEGATIVE': [], 'NEUTRAL': []}
    for item in detailed_results:
        preview = item['text'][:220] + ('...' if len(item['text']) > 220 else '')
        buckets[item['final_label']].append({
            'text': preview,
            'sentiment': {'POSITIVE': 'Positive', 'NEGATIVE': 'Negative', 'NEUTRAL': 'Neutral'}[item['final_label']],
            'confidence': round(item.get('score', 0), 3)
        })

    selected = []
    for label in ['POSITIVE', 'NEGATIVE', 'NEUTRAL']:
        take = 2 if label != 'NEUTRAL' else 1
        selected.extend(buckets[label][:take])
        if len(selected) >= limit:
            break

    return selected[:limit]

def clamp_max_reviews(value, default_value, minimum, maximum):
    try:
        if value is None:
            return default_value
        value = int(value)
        return max(minimum, min(value, maximum))
    except (TypeError, ValueError):
        return default_value


def clamp_max_pages(value, default_value=DEFAULT_SCRAPE_PAGES, minimum=MIN_SCRAPE_PAGES, maximum=MAX_SCRAPE_PAGES):
    try:
        if value is None:
            return default_value
        value = int(value)
        return max(minimum, min(value, maximum))
    except (TypeError, ValueError):
        return default_value

def create_dashboard_result(
    raw_reviews,
    source_url=None,
    max_reviews=None,
    result_id=None,
    review_details=None,
):
    if not raw_reviews:
        raise ValueError("No reviews provided for analysis.")

    filtered_reviews, cleaned_reviews, aligned_details = filter_and_prepare_reviews(
        raw_reviews,
        max_reviews=max_reviews,
        review_details=review_details,
    )

    if not filtered_reviews:
        raise ValueError("No valid reviews found after preprocessing.")

    processing_start = time.time()
    print("\n🎯 === DASHBOARD ANALYSIS STARTING ===")
    if source_url:
        print(f"🔗 Source: {source_url}")
    print(f"📋 Reviews queued: {len(filtered_reviews)} (max={max_reviews or 'all'})")

    batch_size = 32 if len(cleaned_reviews) > 1000 else 50
    print(f"🤖 Running sentiment pipeline (batch={batch_size})...")
    sentiment_results = run_sentiment_pipeline_batch(cleaned_reviews, batch_size=batch_size)
    final_labels, counts, detailed_results = aggregate_sentiment_counts(sentiment_results)

    total_reviews = len(filtered_reviews)
    positive = counts['POSITIVE']
    negative = counts['NEGATIVE']
    neutral = counts['NEUTRAL']
    analysis_time = time.time() - processing_start

    if analysis_time > 0:
        speed = total_reviews / analysis_time
    else:
        speed = total_reviews

    print(f"✅ Analysis complete: {positive} 👍 / {negative} 👎 / {neutral} 😐")
    print(f"⏱️ Time: {analysis_time:.2f}s ({speed:.1f} reviews/sec)")

    result_id = result_id or str(uuid.uuid4())

    # Generate WordCloud
    try:
        all_text = " ".join(cleaned_reviews)
        wc = WordCloud(width=600, height=400, background_color="white").generate(all_text)
        wc_filename = f"wc_{result_id}.png"
        wc_path = os.path.join("frontend", "wordclouds", wc_filename)
        wc.to_file(wc_path)
    except Exception as e:
        print(f"⚠️ Failed to create wordcloud: {e}")
        wc_filename = f"wc_{result_id}_fallback.png"
        wc_path = os.path.join("frontend", "wordclouds", wc_filename)
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, 'Wordcloud unavailable', fontsize=14, ha='center')
        ax.axis('off')
        plt.savefig(wc_path)
        plt.close(fig)

    # Generate Pie Chart
    try:
        fig, ax = plt.subplots()
        labels = []
        sizes = []
        colors = []

        if positive:
            labels.append("Positive")
            sizes.append(positive)
            colors.append("#66bb6a")
        if negative:
            labels.append("Negative")
            sizes.append(negative)
            colors.append("#ef5350")
        if neutral:
            labels.append("Neutral")
            sizes.append(neutral)
            colors.append("#ffa726")

        if not sizes:
            labels = ["Positive", "Negative"]
            sizes = [1, 1]
            colors = ["#66bb6a", "#ef5350"]

        ax.pie(sizes, labels=labels, autopct="%1.1f%%", colors=colors)
        pie_filename = f"pie_{result_id}.png"
        pie_path = os.path.join("frontend", "wordclouds", pie_filename)
        plt.savefig(pie_path)
        plt.close(fig)
    except Exception as e:
        print(f"⚠️ Failed to create pie chart: {e}")
        pie_filename = f"pie_{result_id}_fallback.png"
        pie_path = os.path.join("frontend", "wordclouds", pie_filename)
        fig, ax = plt.subplots()
        ax.text(0.5, 0.5, 'Chart unavailable', fontsize=14, ha='center')
        ax.axis('off')
        plt.savefig(pie_path)
        plt.close(fig)

    # Persist detailed review data
    if save_result_data(result_id, filtered_reviews, final_labels, aligned_details):
        session_payload = {
            "positive": positive,
            "negative": negative,
            "neutral": neutral,
            "total_reviews": total_reviews,
            "pie": f"wordclouds/{pie_filename}" if pie_filename else None,
            "wordcloud": f"wordclouds/{wc_filename}" if wc_filename else None,
            "has_data": True,
            "source_url": source_url,
            "details_available": bool(aligned_details),
        }
    else:
        limited_reviews = build_review_items(
            filtered_reviews,
            final_labels,
            aligned_details,
            limit=10,
        )
        session_payload = {
            "zipped_reviews": limited_reviews,
            "positive": positive,
            "negative": negative,
            "neutral": neutral,
            "total_reviews": total_reviews,
            "pie": f"wordclouds/{pie_filename}" if pie_filename else None,
            "wordcloud": f"wordclouds/{wc_filename}" if wc_filename else None,
            "has_data": False,
            "limited": True,
            "source_url": source_url,
            "details_available": bool(limited_reviews),
        }

    session_key = f'result_{result_id}'
    session[session_key] = session_payload
    session.modified = True

    RESULT_METADATA[result_id] = {
        **session_payload,
        "timestamp": time.time(),
        "has_data": session_payload.get('has_data', False)
    }

    if session_payload.get('has_data'):
        print(f"💾 Stored result data to disk: {result_id}.pkl")
    else:
        print(f"📦 Stored limited result data in session (file save failed)")

    print(f"🏁 Dashboard ready for result {result_id}")
    return result_id, counts, detailed_results


# Clean up old results on startup
cleanup_old_results()

# Load DistilBERT sentiment analysis pipeline (simple version)
try:
    sentiment_pipeline = pipeline(
        "sentiment-analysis", 
        model="distilbert-base-uncased-finetuned-sst-2-english"
    )
    print("✅ DistilBERT model loaded successfully on CPU")
    print("🧠 Model: DistilBERT (distilled version of BERT - faster & lighter)")
except Exception as e:
    print(f"❌ Error loading model: {e}")
    # Fallback to a simpler model or handle the error
    sentiment_pipeline = None

def allowed_file(filename):
    """Check if the uploaded file is a CSV"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() == 'csv'

def process_csv_file(file_path):
    """Process CSV file and extract reviews"""
    try:
        # Try to read the CSV file
        df = pd.read_csv(file_path, encoding='utf-8')
        
        # Look for common column names that might contain reviews
        review_columns = ['review', 'reviews', 'Review', 'Reviews', 'comment', 
                         'Comment', 'text', 'Text', 'feedback', 'Feedback',
                         'opinion', 'Opinion', 'description', 'Description']
        
        review_column = None
        
        # Find the review column
        for col in df.columns:
            if col in review_columns or 'review' in col.lower():
                review_column = col
                break
        
        if review_column is None:
            # If no obvious review column, use the first text column
            for col in df.columns:
                if df[col].dtype == 'object':  # Text column
                    review_column = col
                    break
        
        if review_column is None:
            return None, "No suitable text column found in CSV. Please ensure your CSV has a column with reviews."
        
        # Extract reviews and clean them
        reviews = df[review_column].dropna().astype(str).tolist()
        
        # Filter out very short reviews
        reviews = [review for review in reviews if len(review.strip()) > 10]
        
        if not reviews:
            return None, "No valid reviews found in the CSV file."
        
        print(f"Successfully extracted {len(reviews)} reviews from column '{review_column}'")
        return reviews, None
        
    except UnicodeDecodeError:
        try:
            # Try with different encoding
            df = pd.read_csv(file_path, encoding='latin-1')
            # Repeat the same process...
            review_columns = ['review', 'reviews', 'Review', 'Reviews', 'comment', 
                             'Comment', 'text', 'Text', 'feedback', 'Feedback']
            
            review_column = None
            for col in df.columns:
                if col in review_columns or 'review' in col.lower():
                    review_column = col
                    break
            
            if review_column is None:
                for col in df.columns:
                    if df[col].dtype == 'object':
                        review_column = col
                        break
            
            if review_column is None:
                return None, "No suitable text column found in CSV."
            
            reviews = df[review_column].dropna().astype(str).tolist()
            reviews = [review for review in reviews if len(review.strip()) > 10]
            
            if not reviews:
                return None, "No valid reviews found in the CSV file."
            
            return reviews, None
            
        except Exception as e:
            return None, f"Error reading CSV file: {str(e)}"
    
    except Exception as e:
        return None, f"Error processing CSV file: {str(e)}"

def generate_ai_summary(reviews, sentiments, positive_count, negative_count, neutral_count=0, model_type='perplexity'):
    """Generate AI-powered summary of reviews using specified AI service or local analysis"""
    
    print(f"🎯 Using model: {model_type}")
    
    # If requesting local summary
    if model_type == 'local':
        print("📋 Using local summary")
        return generate_local_summary(reviews, sentiments, positive_count, negative_count, neutral_count)
    
    # Check API keys based on model type
    if model_type == 'deepseek':
        api_key = OPENROUTER_API_KEY  # DeepSeek uses OpenRouter's API
        print(f"🔑 DeepSeek (via OpenRouter) API Key available: {'Yes' if api_key else 'No'}")
    elif model_type == 'perplexity':
        api_key = PERPLEXITY_API_KEY
        print(f"🔑 Perplexity API Key available: {'Yes' if api_key else 'No'}")
    else:
        print(f"❌ Unknown model type: {model_type}")
        return None
    
    if api_key:
        print(f"🔑 API Key starts with: {api_key[:8]}...")
    
    # If no API key, return None to show error
    if not api_key:
        print(f"⚠️ No API key found for {model_type}")
        return None
    
    try:
        # Sample a subset of reviews for summary (to avoid token limits)
        max_reviews = 15
        if len(reviews) > max_reviews:
            # Take a mix of sentiments
            positive_reviews = [r for r, s in zip(reviews, sentiments) if s == 'POSITIVE'][:max_reviews//3]
            negative_reviews = [r for r, s in zip(reviews, sentiments) if s == 'NEGATIVE'][:max_reviews//3]
            neutral_reviews = [r for r, s in zip(reviews, sentiments) if s == 'NEUTRAL'][:max_reviews//3]
            sample_reviews = positive_reviews + negative_reviews + neutral_reviews
            if len(sample_reviews) < max_reviews:
                sample_reviews += reviews[:max_reviews - len(sample_reviews)]
        else:
            sample_reviews = reviews
        
        # Prepare the prompt
        reviews_text = "\n".join([f"- {review[:150]}..." if len(review) > 150 else f"- {review}" for review in sample_reviews[:10]])

        total_reviews = len(reviews) or 1
        positive_pct = positive_count / total_reviews * 100
        negative_pct = negative_count / total_reviews * 100
        neutral_pct = neutral_count / total_reviews * 100
        
        prompt = f"""Analyze these customer reviews and provide a concise summary:

Total Reviews: {total_reviews}
Positive: {positive_count} ({positive_pct:.1f}%)
Negative: {negative_count} ({negative_pct:.1f}%)
Neutral: {neutral_count} ({neutral_pct:.1f}%)

Sample Reviews:
{reviews_text}

Provide a 2-3 sentence summary covering:
1. Overall recommendation
2. Main positive aspects
3. Common issues or neutral observations

Keep it concise and helpful."""

        # Get model configuration
        model_config = AI_MODELS[model_type]
        
        # Prepare headers and data based on model type
        if model_type == 'deepseek':
            headers = {
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json',
                'HTTP-Referer': 'http://localhost:5000',
                'X-Title': 'Sentiment Analyzer App'
            }
        elif model_type == 'perplexity':
            headers = {
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json'
            }
        
        data = {
            'model': model_config['model'],
            'messages': [
                {'role': 'system', 'content': 'You are a helpful assistant that summarizes product reviews concisely.'},
                {'role': 'user', 'content': prompt}
            ],
            'max_tokens': 150,
            'temperature': 0.3
        }
        
        print(f"🤖 Calling {model_config['name']} with model: {model_config['model']}")
        print(f"📝 Prompt length: {len(prompt)} characters")
        
        response = requests.post(model_config['endpoint'], 
                               headers=headers, json=data, timeout=30)
        
        print(f"📡 API Response Status: {response.status_code}")
        
        if response.status_code == 200:
            result = response.json()
            if 'choices' in result and len(result['choices']) > 0:
                summary = result['choices'][0]['message']['content'].strip()
                print(f"✅ AI Summary generated successfully: {len(summary)} characters")
                return summary
            else:
                print(f"❌ Unexpected API response format: {result}")
                return None
        else:
            error_text = response.text[:500]  # Limit error text length
            print(f"❌ API Error: {response.status_code} - {error_text}")
            
            # Check for specific error types
            if response.status_code == 401:
                print("🔒 Authentication failed - check API key")
                if "User not found" in error_text:
                    print("❌ Invalid API key - please get a new key from OpenRouter.ai")
            elif response.status_code == 429:
                print("⏳ Rate limit exceeded - model may be busy")
            elif response.status_code >= 500:
                print("🔧 Server error - API temporarily unavailable")
            
            return None
            
    except Exception as e:
        print(f"AI Summary Error: {str(e)}")
        # Return None to trigger error display instead of local fallback
        return None

def generate_local_summary(reviews, sentiments, positive_count, negative_count, neutral_count=0):
    """Generate a smart local summary without API calls"""
    total_reviews = len(reviews) or 1
    positive_percentage = (positive_count / total_reviews) * 100
    neutral_percentage = (neutral_count / total_reviews) * 100
    
    # Determine overall sentiment
    if positive_percentage >= 70:
        overall = "This product is highly recommended"
    elif positive_percentage >= 55:
        overall = "This product receives generally positive feedback"
    elif positive_percentage >= 45:
        overall = "This product has mixed reviews"
    else:
        overall = "This product has mostly negative feedback"
    
    # Find common positive words
    positive_reviews = [r for r, s in zip(reviews, sentiments) if s == 'POSITIVE']
    negative_reviews = [r for r, s in zip(reviews, sentiments) if s == 'NEGATIVE']
    neutral_reviews = [r for r, s in zip(reviews, sentiments) if s == 'NEUTRAL']
    
    # Common positive keywords
    positive_keywords = ['good', 'great', 'excellent', 'amazing', 'love', 'perfect', 'quality', 'fast', 'easy', 'recommend']
    negative_keywords = ['bad', 'terrible', 'poor', 'waste', 'disappointed', 'broken', 'slow', 'expensive', 'worst']
    
    pos_mentions = []
    neg_mentions = []
    
    # Count keyword mentions
    all_positive_text = ' '.join(positive_reviews).lower()
    all_negative_text = ' '.join(negative_reviews).lower()
    
    for keyword in positive_keywords:
        if keyword in all_positive_text:
            pos_mentions.append(keyword)
    
    for keyword in negative_keywords:
        if keyword in all_negative_text:
            neg_mentions.append(keyword)
    
    # Build summary
    summary = (f"{overall} with {positive_count} positive, {negative_count} negative"
               f" and {neutral_count} neutral reviews out of {total_reviews} total"
               f" ({positive_percentage:.1f}% positive, {neutral_percentage:.1f}% neutral).")
    
    if pos_mentions:
        summary += f" Customers frequently mention: {', '.join(pos_mentions[:3])}."
    
    if neg_mentions and negative_count > 0:
        summary += f" Common concerns include: {', '.join(neg_mentions[:2])}."
    
    if neutral_reviews:
        summary += " Neutral feedback highlights balanced opinions among reviewers."

    return summary

@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        # Start total timing
        total_start_time = time.time()
        print(f"\n🎯 === SENTIMENT ANALYSIS STARTING ===")
        print(f"⏰ Total process start time: {time.strftime('%H:%M:%S')}")
        
        reviews = None
        review_details = None
        error_msg = None
        pages_used = None
        selected_strategy = resolve_scraper_strategy(request.form.get("scrape_strategy"))
        strategy_used = None
        
        # Check if it's a file upload or URL input
        if 'csv_file' in request.files and request.files['csv_file'].filename != '':
            # Handle CSV file upload
            file = request.files['csv_file']
            
            if file and allowed_file(file.filename):
                try:
                    filename = secure_filename(file.filename)
                    file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                    file.save(file_path)
                    
                    print(f"Processing CSV file: {filename}")
                    reviews, error_msg = process_csv_file(file_path)
                    
                    # Clean up uploaded file
                    os.remove(file_path)
                    
                    if error_msg:
                        flash(error_msg, 'error')
                        return redirect(url_for('index'))
                        
                except Exception as e:
                    error_msg = f"Error processing uploaded file: {str(e)}"
                    flash(error_msg, 'error')
                    return redirect(url_for('index'))
            else:
                error_msg = "Please upload a valid CSV file."
                flash(error_msg, 'error')
                return redirect(url_for('index'))
        
        elif 'link' in request.form and request.form['link'].strip():
            # Handle URL scraping
            link = request.form["link"]
            print(f"Received URL: {link}")  # Debug

            selected_pages = clamp_max_pages(
                request.form.get("max_pages"),
                DEFAULT_SCRAPE_PAGES,
                MIN_SCRAPE_PAGES,
                MAX_SCRAPE_PAGES,
            )
            pages_used = selected_pages
            
            # Scrape reviews from Amazon or Flipkart
            print("Starting scraping...")  # Debug
            scrape_payload = scrape_reviews(
                link,
                max_pages=selected_pages,
                strategy=selected_strategy,
            )
            reviews = scrape_payload.get('reviews', [])
            review_details = scrape_payload.get('details', [])
            scrape_error = scrape_payload.get('error')
            strategy_used = (
                scrape_payload.get('strategy_used')
                or scrape_payload.get('strategy')
                or selected_strategy
            )
            pages_used = scrape_payload.get('max_pages', pages_used)

            print(f"Scraper returned {len(reviews)} reviews")  # Debug
            print(f"First few reviews: {reviews[:3]}")  # Debug

            if scrape_error and not reviews:
                error_msg = scrape_error
                print(f"Error: {error_msg}")
                flash(error_msg, 'error')
                return redirect(url_for('index'))
        
        else:
            error_msg = "Please provide either a product URL or upload a CSV file."
            flash(error_msg, 'error')
            return redirect(url_for('index'))
        
        if not reviews:
            flash(error_msg or "No reviews found.", 'error')
            return redirect(url_for('index'))

        source_reference = None
        if 'link' in locals():
            normalized_link = normalize_product_url(link)
            source_reference = normalized_link or link
        elif 'file' in locals():
            source_reference = 'CSV Upload'

        try:
            result_id, _, _ = create_dashboard_result(
                reviews,
                source_url=source_reference,
                review_details=review_details,
            )
        except ValueError as validation_error:
            flash(str(validation_error), 'error')
            return redirect(url_for('index'))
        except Exception as processing_error:
            print(f"❌ Analysis failed: {processing_error}")
            flash(f"Error analyzing sentiment: {processing_error}", 'error')
            return redirect(url_for('index'))

        session_key = f'result_{result_id}'
        if session_key in session:
            session_payload = session[session_key]
            if pages_used is not None:
                session_payload['max_pages'] = pages_used
            if strategy_used:
                session_payload['scraper_strategy'] = strategy_used
            session[session_key] = session_payload
            session.modified = True
        if result_id in RESULT_METADATA:
            if pages_used is not None:
                RESULT_METADATA[result_id]['max_pages'] = pages_used
            if strategy_used:
                RESULT_METADATA[result_id]['scraper_strategy'] = strategy_used

        # Redirect to results page to prevent form resubmission
        return redirect(url_for('results', result_id=result_id))

    return render_template(
        "index.html",
        scraper_strategies=SCRAPER_STRATEGIES,
        scraper_strategy_labels=SCRAPER_STRATEGY_LABELS,
        selected_scraper_strategy=DEFAULT_SCRAPER_STRATEGY,
        min_scrape_pages=MIN_SCRAPE_PAGES,
        max_scrape_pages=MAX_SCRAPE_PAGES,
        selected_max_pages=DEFAULT_SCRAPE_PAGES,
        default_scrape_pages=DEFAULT_SCRAPE_PAGES,
    )

@app.route("/results/<result_id>")
def results(result_id):
    """Display results and prevent form resubmission"""
    result_key = f'result_{result_id}'
    result = session.get(result_key)

    if not result:
        metadata = RESULT_METADATA.get(result_id)
        if not metadata:
            flash("Results not found or expired. Please run analysis again.", 'error')
            return redirect(url_for('index'))
        result = metadata.copy()
    else:
        RESULT_METADATA[result_id] = {**result, "timestamp": time.time(), "has_data": result.get('has_data', False)}

    result.setdefault('neutral', 0)
    
    # Load full data from file if available
    if result.get('has_data', False):
        file_data = load_result_data(result_id)
        if file_data:
            # Combine session data with file data
            result['zipped_reviews'] = build_review_items(
                file_data.get('reviews', []),
                file_data.get('sentiments', []),
                file_data.get('details'),
            )
            result['details_available'] = bool(file_data.get('details'))
        else:
            # File not found, create minimal display
            result['zipped_reviews'] = []
            flash("Some review data may not be available. Charts and summary will still work.", 'warning')
    elif 'zipped_reviews' not in result:
        result['zipped_reviews'] = []

    # Don't clean up session here - keep it for AI summary generation
    selected_strategy = result.get('scraper_strategy') or DEFAULT_SCRAPER_STRATEGY
    selected_pages = result.get('max_pages') if result.get('max_pages') is not None else DEFAULT_SCRAPE_PAGES

    return render_template(
        "index.html",
        result=result,
        result_id=result_id,
        scraper_strategies=SCRAPER_STRATEGIES,
        scraper_strategy_labels=SCRAPER_STRATEGY_LABELS,
        selected_scraper_strategy=selected_strategy,
        min_scrape_pages=MIN_SCRAPE_PAGES,
        max_scrape_pages=MAX_SCRAPE_PAGES,
        selected_max_pages=selected_pages,
        default_scrape_pages=DEFAULT_SCRAPE_PAGES,
    )

@app.route("/api/quick_summary", methods=["POST"])
def api_quick_summary():
    prune_summary_cache()
    prune_scrape_cache()

    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"error": "Invalid JSON payload."}), 400

    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object."}), 400

    url = data.get("url")
    if not url:
        return jsonify({"error": "Missing required field: url"}), 400

    normalized_url = normalize_product_url(url)
    if not normalized_url or not is_supported_product_url(normalized_url):
        return jsonify({"error": "Only Amazon or Flipkart product URLs are supported."}), 422

    max_reviews = clamp_max_reviews(
        data.get("max_reviews"),
        DEFAULT_QUICK_SUMMARY_REVIEWS,
        MIN_QUICK_SUMMARY_REVIEWS,
        MAX_QUICK_SUMMARY_REVIEWS
    )

    max_pages = clamp_max_pages(data.get("max_pages"))
    strategy_param = data.get("strategy") or data.get("scrape_strategy")
    selected_strategy = resolve_scraper_strategy(strategy_param)

    cache_max_pages = max_pages if selected_strategy == STRATEGY_SELENIUM else None

    cache_key = (normalized_url, max_reviews, cache_max_pages, selected_strategy)
    cached_entry = SUMMARY_CACHE.get(cache_key)
    now = time.time()

    if cached_entry and now - cached_entry['timestamp'] < SUMMARY_CACHE_TTL:
        cached_response = cached_entry['data'].copy()
        cached_response['cached'] = True
        return jsonify(cached_response)

    scrape_cache_key = (normalized_url, cache_max_pages, selected_strategy)
    cache_entry = SCRAPE_CACHE.get(scrape_cache_key)
    if cache_entry and now - cache_entry.get('timestamp', 0) < SCRAPE_CACHE_TTL:
        scrape_payload = cache_entry.get('payload', {}).copy()
        cache_entry['timestamp'] = now
    else:
        scrape_payload = scrape_reviews(
            normalized_url,
            max_pages=max_pages,
            strategy=selected_strategy,
        )
        SCRAPE_CACHE[scrape_cache_key] = {
            'timestamp': now,
            'payload': scrape_payload,
            'max_pages': scrape_payload.get('max_pages', cache_max_pages),
            'strategy': scrape_payload.get('strategy_used') or scrape_payload.get('strategy') or selected_strategy,
        }

    reviews = scrape_payload.get('reviews', [])
    scrape_error = scrape_payload.get('error')
    strategy_used = (
        scrape_payload.get('strategy_used')
        or scrape_payload.get('strategy')
        or selected_strategy
    )
    max_pages_used = scrape_payload.get('max_pages', max_pages)

    filtered_reviews, cleaned_reviews, _ = filter_and_prepare_reviews(
        reviews,
        max_reviews=max_reviews,
    )

    if not filtered_reviews:
        message = scrape_error or "No reviews found for the provided product."
        return jsonify({"error": message}), 503

    try:
        sentiment_results = run_sentiment_pipeline_batch(cleaned_reviews, batch_size=32)
    except RuntimeError as model_error:
        return jsonify({"error": str(model_error)}), 503
    except Exception as processing_error:
        print(f"❌ Quick summary analysis failed: {processing_error}")
        return jsonify({"error": "Sentiment analysis failed."}), 500

    _, counts, detailed_results = aggregate_sentiment_counts(sentiment_results)
    total = max(1, sum(counts.values()))

    percentages = {
        'positive_percentage': round((counts['POSITIVE'] / total) * 100, 2),
        'negative_percentage': round((counts['NEGATIVE'] / total) * 100, 2),
        'neutral_percentage': round((counts['NEUTRAL'] / total) * 100, 2)
    }

    samples = select_sample_reviews(detailed_results)
    overall = determine_overall_sentiment(counts)

    product_token = encode_product_id(normalized_url)
    redirect_kwargs = {
        'product_id': product_token,
        'max_reviews': DEFAULT_DASHBOARD_REVIEWS,
    }
    if max_pages_used is not None:
        redirect_kwargs['max_pages'] = max_pages_used
    if strategy_used:
        redirect_kwargs['strategy'] = strategy_used
    redirect_url = url_for('detail_view', _external=True, **redirect_kwargs)

    response_payload = {
        "positive_count": counts['POSITIVE'],
        "negative_count": counts['NEGATIVE'],
        "neutral_count": counts['NEUTRAL'],
        **percentages,
        "overall": overall,
        "sample_reviews": samples,
        "redirect_url": redirect_url,
        "cached": False,
        "product_title": None,
        "total_reviews_analyzed": sum(counts.values()),
        "max_reviews_requested": max_reviews,
        "max_pages_requested": max_pages,
        "max_pages_used": max_pages_used,
        "strategy_used": strategy_used,
        "strategy_requested": selected_strategy,
    }

    SUMMARY_CACHE[cache_key] = {
        'timestamp': now,
        'data': response_payload.copy()
    }

    return jsonify(response_payload)

@app.route("/detail")
def detail_view():
    product_token = request.args.get('product_id')
    if not product_token:
        flash("Missing product reference.", 'error')
        return redirect(url_for('index'))

    try:
        product_url = decode_product_id(product_token)
    except Exception:
        flash("Invalid product reference.", 'error')
        return redirect(url_for('index'))

    normalized_url = normalize_product_url(product_url)
    if not normalized_url or not is_supported_product_url(normalized_url):
        flash("Unsupported product URL.", 'error')
        return redirect(url_for('index'))

    max_reviews = clamp_max_reviews(
        request.args.get('max_reviews'),
        DEFAULT_DASHBOARD_REVIEWS,
        MIN_DASHBOARD_REVIEWS,
        MAX_DASHBOARD_REVIEWS
    )

    max_pages = clamp_max_pages(request.args.get('max_pages'))
    strategy_param = request.args.get('strategy')
    selected_strategy = resolve_scraper_strategy(strategy_param)
    cache_max_pages = max_pages if selected_strategy == STRATEGY_SELENIUM else None

    prune_scrape_cache()

    scrape_cache_key = (normalized_url, cache_max_pages, selected_strategy)
    cache_entry = SCRAPE_CACHE.get(scrape_cache_key)
    now = time.time()
    if cache_entry and now - cache_entry.get('timestamp', 0) < SCRAPE_CACHE_TTL:
        scrape_payload = cache_entry.get('payload', {}).copy()
        cache_entry['timestamp'] = now
    else:
        scrape_payload = scrape_reviews(
            normalized_url,
            max_pages=max_pages,
            strategy=selected_strategy,
        )
        SCRAPE_CACHE[scrape_cache_key] = {
            'timestamp': now,
            'payload': scrape_payload,
            'max_pages': scrape_payload.get('max_pages', cache_max_pages),
            'strategy': scrape_payload.get('strategy_used') or scrape_payload.get('strategy') or selected_strategy,
        }

    reviews = scrape_payload.get('reviews', [])
    review_details = scrape_payload.get('details', [])
    scrape_error = scrape_payload.get('error')
    strategy_used = (
        scrape_payload.get('strategy_used')
        or scrape_payload.get('strategy')
        or selected_strategy
    )
    max_pages_used = scrape_payload.get('max_pages', cache_max_pages)

    if not reviews:
        flash(scrape_error or "Unable to retrieve reviews for the requested product.", 'error')
        return redirect(url_for('index'))

    try:
        result_id, _, _ = create_dashboard_result(
            reviews,
            source_url=normalized_url,
            max_reviews=max_reviews,
            review_details=review_details,
        )
    except ValueError as validation_error:
        flash(str(validation_error), 'error')
        return redirect(url_for('index'))
    except Exception as processing_error:
        print(f"❌ Detailed analysis failed: {processing_error}")
        flash("Failed to generate detailed analysis. Please try again later.", 'error')
        return redirect(url_for('index'))

    session_key = f'result_{result_id}'
    if session_key in session:
        session_payload = session[session_key]
        session_payload['max_pages'] = max_pages_used
        if strategy_used:
            session_payload['scraper_strategy'] = strategy_used
        session[session_key] = session_payload
        session.modified = True
    if result_id in RESULT_METADATA:
        RESULT_METADATA[result_id]['max_pages'] = max_pages_used
        if strategy_used:
            RESULT_METADATA[result_id]['scraper_strategy'] = strategy_used

    return redirect(url_for('results', result_id=result_id))

@app.route("/generate_summary/<result_id>", methods=["POST"])
def generate_summary(result_id):
    """Generate AI summary for the given result"""
    try:
        result_key = f'result_{result_id}'
        
        if result_key not in session:
            return jsonify({"error": "Results not found or expired. Please re-run your analysis."}), 404
        
        result = session[result_key]
        
        # Get model type from request data (default to perplexity)
        request_data = request.get_json() or {}
        model_type = request_data.get('model_type', 'perplexity')
        
        # Load reviews and sentiments from file or session
        if result.get('has_data', False):
            file_data = load_result_data(result_id)
            if file_data:
                reviews = file_data['reviews']
                sentiments = file_data['sentiments']
            else:
                return jsonify({"error": "Review data not available. Please re-run your analysis."}), 404
        else:
            # Fallback to session data (limited)
            if 'zipped_reviews' in result:
                reviews = []
                sentiments = []
                for item in result['zipped_reviews']:
                    comment = item.get('comment')
                    if not comment:
                        continue
                    reviews.append(comment)
                    sentiments.append(item.get('sentiment', 'NEUTRAL'))
            else:
                return jsonify({"error": "No review data available."}), 404
        
        print(f"🔍 Generating summary for {len(reviews)} reviews using {model_type}")
        
        # Generate AI summary with specified model
        summary = generate_ai_summary(
            reviews,
            sentiments,
            result.get('positive', 0),
            result.get('negative', 0),
            result.get('neutral', 0),
            model_type
        )
        
        if summary:
            return jsonify({"summary": summary, "model_used": AI_MODELS[model_type]['name']})
        else:
            # API failed, show error with retry option
            model_name = AI_MODELS.get(model_type, {}).get('name', model_type)
            return jsonify({"error": f"{model_name} service temporarily unavailable. Please try again or select a different model."}), 503
            
    except Exception as e:
        print(f"❌ Summary generation failed: {str(e)}")
        return jsonify({"error": f"Summary generation failed: {str(e)}"}), 500

@app.route("/get_models", methods=["GET"])
def get_models():
    """Get available AI models for the dropdown"""
    try:
        models = []
        for key, config in AI_MODELS.items():
            # Check if API key is available for this model
            if key == 'deepseek':
                available = bool(OPENROUTER_API_KEY)
            elif key == 'perplexity':
                available = bool(PERPLEXITY_API_KEY)
            else:  # local
                available = True
            
            models.append({
                'id': key,
                'name': config['name'],
                'icon': config['icon'],
                'available': available
            })
        
        return jsonify({"models": models})
    except Exception as e:
        print(f"❌ Failed to get models: {str(e)}")
        return jsonify({"error": f"Failed to get models: {str(e)}"}), 500

@app.route("/generate_local_summary/<result_id>", methods=["POST"])
def generate_local_summary_route(result_id):
    """Generate local summary for the given result"""
    try:
        result_key = f'result_{result_id}'
        
        if result_key not in session:
            return jsonify({"error": "Results not found or expired. Please re-run your analysis."}), 404
        
        result = session[result_key]
        
        # Load reviews and sentiments from file or session
        if result.get('has_data', False):
            file_data = load_result_data(result_id)
            if file_data:
                reviews = file_data['reviews']
                sentiments = file_data['sentiments']
            else:
                return jsonify({"error": "Review data not available. Please re-run your analysis."}), 404
        else:
            # Fallback to session data (limited)
            if 'zipped_reviews' in result:
                reviews = []
                sentiments = []
                for item in result['zipped_reviews']:
                    comment = item.get('comment')
                    if not comment:
                        continue
                    reviews.append(comment)
                    sentiments.append(item.get('sentiment', 'NEUTRAL'))
            else:
                return jsonify({"error": "No review data available."}), 404
        
        print(f"📋 Generating local summary for {len(reviews)} reviews")
        
        # Generate local summary
        summary = generate_local_summary(
            reviews,
            sentiments,
            result.get('positive', 0),
            result.get('negative', 0),
            result.get('neutral', 0)
        )
        
        return jsonify({"summary": summary})
            
    except Exception as e:
        print(f"❌ Local summary generation failed: {str(e)}")
        return jsonify({"error": f"Local summary generation failed: {str(e)}"}), 500

if __name__ == "__main__":
    # Clean up old result files on startup
    cleanup_old_results()
    app.run(debug=True)
