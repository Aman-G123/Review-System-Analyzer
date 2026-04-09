# 🎯 Sentiment Analyzer App

A powerful Flask-based web application that analyzes customer sentiment from product reviews using AI models and machine learning.

## ✨ Features

- **Multi-Source Input**: Analyze reviews from Amazon/Flipkart URLs or upload CSV files
- **Resilient Scraping**: Selenium + Microsoft Edge WebDriver fetches dynamic reviews with a basic HTTP fallback
- **AI-Powered Summaries**: Get intelligent summaries using multiple AI models:
  - 🧠 DeepSeek (Chat V3.1 Free)
  - 🔍 Perplexity (Sonar)
  - 📋 Local Analysis (No API required)
- **Advanced NLP**: Uses DistilBERT for accurate sentiment classification
- **Visual Analytics**: Word clouds and sentiment distribution charts
- **Dark/Light Themes**: Beautiful glassmorphism UI with theme switching
- **Real-time Processing**: Live progress updates and results
- **Scrape Control**: Choose how many review pages to fetch (default 5) in both the web app and browser extension
- **Strategy Selection**: Switch between the fast basic scraper and deeper Selenium workflow per analysis (web + extension)

## 🚀 Quick Start

### Prerequisites

- Python 3.8 or higher
- pip (Python package installer)

### Installation

1. **Clone or download this repository**
   ```bash
   git clone <repository-url>
   cd SentimentAnalyzerApp
   ```

2. **Create a virtual environment (recommended)**
   ```bash
   python -m venv .venv
   
   # On Windows:
   .venv\Scripts\activate
   
   # On macOS/Linux:
   source .venv/bin/activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Ensure Microsoft Edge (Chromium) is installed**
   - The Selenium scraper launches Edge in headless mode.
   - webdriver-manager downloads the matching `msedgedriver.exe` automatically.
   - If your environment lacks internet access, download the driver manually and set the `MS_EDGEDRIVER` environment variable to its path.

5. **Set up API keys (optional but recommended)**
   
   For AI summaries, you'll need API keys. Edit `app.py` and replace:
   
   ```python
   # Line 27-28 in app.py
   OPENROUTER_API_KEY = 'your-openrouter-api-key-here'
   PERPLEXITY_API_KEY = 'your-perplexity-api-key-here'
   ```
   
   **Get API Keys:**
   - OpenRouter: https://openrouter.ai/ (for DeepSeek)
   - Perplexity: https://perplexity.ai/ (for Perplexity Sonar)
   
   **Note**: Local analysis works without any API keys!

6. **Run the application**
   ```bash
   python app.py
   ```

7. **Open your browser**
   ```
   http://127.0.0.1:5000
   ```

## 📖 How to Use

### Method 1: URL Analysis
1. Paste an Amazon or Flipkart product URL
2. Click "Analyze Sentiment"
3. Wait for scraping and analysis to complete
4. View results with charts and summaries

### Method 2: CSV Upload
1. Upload a CSV file with a 'review' column
2. Click "Analyze CSV"
3. Get instant sentiment analysis results

### AI Summaries
1. After analysis, select your preferred AI model
2. Click "Generate Summary" for intelligent insights
3. Try different models for varied perspectives

## 🌐 Quick Summary API (Extension & Automation)

Use the lightweight `/api/quick_summary` endpoint for instant counts and verdicts without loading the full dashboard.

### Endpoint
- **URL**: `POST http://127.0.0.1:5000/api/quick_summary`
- **Body** (`application/json`):

```json
{
   "url": "https://www.amazon.in/dp/ABC1234567",
   "max_reviews": 40,   // optional, defaults to 50, capped at 100
   "max_pages": 5,      // optional, defaults to 5, clamped between 1 and 20
   "strategy": "selenium" // optional, "selenium" (default) or "basic"
}
```

### Sample Response

```json
{
   "positive_count": 28,
   "negative_count": 9,
   "neutral_count": 3,
   "positive_percentage": 70.0,
   "negative_percentage": 22.5,
   "neutral_percentage": 7.5,
   "overall": "Positive",
   "sample_reviews": [
      {"text": "Great battery backup!", "sentiment": "Positive", "confidence": 0.98},
      {"text": "Heating issues after an hour.", "sentiment": "Negative", "confidence": 0.88}
   ],
   "redirect_url": "http://127.0.0.1:5000/detail?product_id=...",
   "cached": false,
   "total_reviews_analyzed": 40,
   "max_pages_requested": 5,
   "max_pages_used": 5,
   "strategy_used": "selenium"
}
```

> Tip: call the API twice to see the `cached` flag flip to `true` (responses are cached for 15 minutes per URL + review limit + scraper strategy).

### Quick Test with `curl`

```bash
curl -X POST http://127.0.0.1:5000/api/quick_summary \
   -H "Content-Type: application/json" \
   -d '{"url":"https://www.amazon.in/dp/B0C1234567","max_reviews":40,"max_pages":5,"strategy":"selenium"}'
```

## 🧩 Microsoft Edge Extension

The `extension/` directory contains a Manifest V3 Edge (Chromium) popup that talks to the new API and deep-links into the full dashboard.

### Load the Unpacked Extension
1. Launch **Microsoft Edge** and open `edge://extensions/`.
2. Enable **Developer mode** (toggle in the sidebar).
3. Click **Load unpacked** and select the `SentimentAnalyzerApp/extension` folder.
4. Pin the "Sentiment Quick Summary" icon for quick access.

### Using the Popup
1. Start the Flask server (`python app.py`).
2. Open an Amazon or Flipkart product page, then click the extension icon.
3. Set the desired number of review pages (default 5), choose **Scraper** mode (Basic ↔ Selenium), paste or auto-fill the URL, and hit **Analyze**.
4. View thumbs-up/down/neutral counts, the verdict chip, and review snippets.
5. Click **Open Full Analysis ↗** to launch the detailed dashboard (the backend reruns analysis with a higher review cap).

> The popup gracefully handles timeouts and displays friendly errors if the Flask API is offline or given an unsupported URL.

## 🛠️ Technical Details

### Core Technologies
- **Backend**: Flask (Python web framework)
- **ML Model**: DistilBERT (sentiment classification)
- **AI APIs**: OpenRouter (DeepSeek), Perplexity
- **Frontend**: HTML5, CSS3, JavaScript
- **Visualization**: Matplotlib, WordCloud
- **Scraping**: Selenium + Microsoft Edge WebDriver (primary), Requests + BeautifulSoup (fallback)

### Project Structure
```
SentimentAnalyzerApp/
├── app.py                 # Main Flask application
├── scraper.py            # Web scraping orchestrator (Selenium + fallback)
├── scraper_selenium.py   # Selenium Edge scraper for Amazon/Flipkart
├── requirements.txt      # Python dependencies
├── README.md            # This file
├── extension/            # Edge extension (Manifest V3)
│   ├── manifest.json
│   ├── popup.html
│   ├── popup.css
│   └── popup.js
└── frontend/
    ├── index.html       # Main UI template
    ├── css/style.css    # Styling
    └── wordclouds/      # Generated visualizations
```

## 🔧 Configuration

### Environment Variables (Optional)
Instead of editing the code, you can set environment variables:

```bash
# Windows
set OPENROUTER_API_KEY=your-key-here
set PERPLEXITY_API_KEY=your-key-here
set SCRAPER_DISABLE_SELENIUM=0   # set to 1 to force basic scraper
set SCRAPER_SELENIUM_HEADLESS=1  # set to 0 to view the Edge browser
set SCRAPER_PASSKEY_TIMEOUT=5    # optional; raise only if the Amazon passkey screen loads slowly

# macOS/Linux
export OPENROUTER_API_KEY=your-key-here
export PERPLEXITY_API_KEY=your-key-here
export SCRAPER_DISABLE_SELENIUM=0
export SCRAPER_SELENIUM_HEADLESS=1
export SCRAPER_PASSKEY_TIMEOUT=5
```

Default passkey wait is **5 seconds**; the scraper automatically adds a short grace period only when the Amazon page is still loading.

### Customization
- Modify AI prompts in `generate_ai_summary()` function
- Adjust review limits and processing parameters
- Customize UI themes in `frontend/css/style.css`

## 🐛 Troubleshooting

### Common Issues

1. **Module not found errors**
   ```bash
   pip install -r requirement.txt
   ```

2. **API key errors**
   - Check that API keys are valid and active
   - Use Local Analysis if no API keys available

3. **Scraping issues**
   - Some websites have anti-bot protection
   - Try different URLs or use CSV upload instead

4. **Memory issues**
   - Large models require sufficient RAM
   - Close other applications if needed

### Getting Help
- Check the console output for detailed error messages
- The app provides helpful error messages in the UI
- All models gracefully fall back to local analysis

## 📊 Sample Data
The app works with any CSV containing a 'review' column. Example:
```csv
review
"Great product, highly recommended!"
"Poor quality, disappointed with purchase"
"Amazing value for money"
```

## ✅ Testing Checklist
- [ ] Hit `POST /api/quick_summary` with Amazon/Flipkart URLs (e.g., via `curl`).
- [ ] Verify the Edge popup fetches data, shows counts, and renders the verdict.
- [ ] Follow the "Open Full Analysis" link to confirm the dashboard renders with charts and reviews.
- [ ] Call the API twice to ensure cached responses are returned.
- [ ] Try an invalid URL to confirm friendly error handling in the popup and API.

## 🤝 Contributing
Feel free to submit issues, feature requests, or pull requests to improve this project!

## 📄 License
This project is open source and available under the MIT License.
