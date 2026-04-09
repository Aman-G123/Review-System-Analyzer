"""Amazon review scraper using the user's manual Selenium workflow.

This module integrates the user-provided Selenium script nearly verbatim, wrapping it in
callable utilities so the rest of the application can trigger the scrape, export the
results to CSV, and read the resulting data back into memory.
"""
from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import pandas as pd
from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.microsoft import EdgeChromiumDriverManager

# ---------------------------------------------------------------------------
# Configuration constants (mirroring the original script defaults)
# ---------------------------------------------------------------------------
DEFAULT_MAX_PAGES = 10
DEFAULT_MAX_REVIEWS = 120
DEFAULT_SLEEP_SECONDS = float(os.getenv("SCRAPER_SLEEP_SECONDS", "0.5"))
DEFAULT_MAX_DURATION = float(os.getenv("SCRAPER_MAX_SECONDS", "15"))
AMAZON_HOME_URL = "https://www.amazon.in/"
EDGE_DRIVER_SCRIPT_PATH = Path(r"E:\Scraper\edgedriver_win64\msedgedriver.exe")
DEFAULT_OUTPUT_DIR = Path("temp_results")
AMAZON_LOGIN_EMAIL = os.getenv("SCRAPER_AMAZON_EMAIL", "dipanshujoshi2005@gmail.com")
AMAZON_LOGIN_PASSWORD = os.getenv("SCRAPER_AMAZON_PASSWORD")
SKIP_LOGIN = os.getenv("SCRAPER_SKIP_LOGIN", "0").lower() in {"1", "true", "yes"}
PASSKEY_MAX_WAIT_SECONDS = float(os.getenv("SCRAPER_PASSKEY_TIMEOUT", "5"))
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_4) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/83.0.4103.61 Safari/537.36"
)

ASIN_REGEX_PATTERNS = (
    r"/dp/([A-Z0-9]{10})",
    r"/gp/product/([A-Z0-9]{10})",
    r"/product/([A-Z0-9]{10})",
    r"/ASIN/([A-Z0-9]{10})",
    r"asin=([A-Z0-9]{10})",
)


@dataclass
class ManualAmazonScrapeResult:
    reviews: List[str]
    details: List[Dict[str, Any]]
    csv_path: Path
    elapsed: float


# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def _resolve_edge_driver_path() -> Path:
    """Locate the Edge WebDriver, honoring the script's hard-coded path first."""
    if EDGE_DRIVER_SCRIPT_PATH.exists():
        return EDGE_DRIVER_SCRIPT_PATH

    env_candidates = (
        os.getenv("MS_EDGEDRIVER"),
        os.getenv("EDGEWEBDRIVER"),
        os.getenv("SCRAPER_EDGE_DRIVER"),
    )
    for candidate in env_candidates:
        if not candidate:
            continue
        candidate_path = Path(candidate).expanduser()
        if candidate_path.is_dir():
            executable = candidate_path / "msedgedriver.exe"
        else:
            executable = candidate_path
        if executable.exists():
            return executable

    # Fall back to webdriver-manager if no local copy is available
    try:
        return Path(EdgeChromiumDriverManager().install())
    except Exception as exc:  # pragma: no cover - installation errors surface to caller
        raise RuntimeError(
            "Edge WebDriver not found. Please install it manually or set MS_EDGEDRIVER."
        ) from exc


def _build_edge_options() -> webdriver.EdgeOptions:
    options = webdriver.EdgeOptions()
    options.use_chromium = True
    options.add_argument(f"user-agent={USER_AGENT}")
    options.add_argument("--log-level=3")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-component-update")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--headless=new")
    options.add_argument("--enable-unsafe-swiftshader")
    options.add_experimental_option("excludeSwitches", ["enable-logging"])
    return options


def _parse_rating_value(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)", text)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _normalise_lists(data: Dict[str, List[str]]) -> None:
    """Ensure all value lists share the same length by padding with 'N/A'."""
    anchor_length = len(data.get("comments", []))
    if anchor_length == 0:
        anchor_length = max((len(lst) for lst in data.values()), default=0)

    for key, values in data.items():
        if len(values) < anchor_length:
            values.extend(["N/A"] * (anchor_length - len(values)))
        elif len(values) > anchor_length:
            data[key] = values[:anchor_length]


def _extract_asin(url: str) -> Optional[str]:
    if not url:
        return None
    for pattern in ASIN_REGEX_PATTERNS:
        match = re.search(pattern, url, flags=re.IGNORECASE)
        if match:
            return match.group(1).upper()
    return None


# ---------------------------------------------------------------------------
# Core scraper implementation (close to the provided script)
# ---------------------------------------------------------------------------


class ManualAmazonScraper:
    def __init__(
        self,
        product_url: str,
        *,
        max_pages: int = DEFAULT_MAX_PAGES,
        max_reviews: int = DEFAULT_MAX_REVIEWS,
        output_dir: Path = DEFAULT_OUTPUT_DIR,
        max_duration: float = DEFAULT_MAX_DURATION,
    ) -> None:
        self.product_url = product_url
        self.max_pages = max_pages
        self.max_reviews = max_reviews
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        parsed = urlparse(product_url)
        self._parsed_url = parsed
        self.is_review_url = "/product-reviews/" in (parsed.path or "")
        self.max_duration = max(5.0, float(max_duration)) if max_duration else None

    # Public API -----------------------------------------------------------
    def run(self) -> ManualAmazonScrapeResult:
        start = time.time()
        driver = self._build_driver()
        try:
            self._navigate_to_product(driver)
            if self.is_review_url:
                try:
                    self._wait_for_reviews(driver, timeout=12)
                except TimeoutException:
                    print("Initial review page load timed out; attempting refresh via navigation.")
                    if not self._navigate_to_reviews_direct(driver):
                        self._open_review_page(driver)
            else:
                try:
                    self._open_review_page(driver)
                except RuntimeError:
                    if not self._navigate_to_reviews_direct(driver):
                        raise
            data = self._scrape_reviews(driver)
        finally:
            try:
                driver.quit()
            except Exception:
                pass

        _normalise_lists(data)
        csv_path = self._export_to_csv(data)
        details = self._build_details(data, csv_path)
        elapsed = time.time() - start
        reviews = [detail["body"] for detail in details]
        return ManualAmazonScrapeResult(reviews=reviews, details=details, csv_path=csv_path, elapsed=elapsed)

    # Internal helpers ----------------------------------------------------
    def _build_driver(self) -> webdriver.Edge:
        driver_path = _resolve_edge_driver_path()
        service = EdgeService(executable_path=str(driver_path))
        options = _build_edge_options()
        try:
            driver = webdriver.Edge(service=service, options=options)
        except WebDriverException as exc:
            raise RuntimeError(f"Failed to start Edge WebDriver: {exc}") from exc
        try:
            driver.set_page_load_timeout(20)
        except Exception:
            pass
        return driver

    def _navigate_to_product(self, driver: webdriver.Edge) -> None:
        driver.get(self.product_url)
        if self._handle_login_prompt_if_present(driver):
            return
        if self.is_review_url:
            try:
                self._wait_for_reviews(driver, timeout=12)
            except TimeoutException:
                pass
        else:
            try:
                WebDriverWait(driver, 8).until(
                    EC.presence_of_element_located((
                        By.XPATH,
                        "//a[contains(@href, 'product-reviews') or @data-hook='see-all-reviews-link-foot']",
                    ))
                )
            except TimeoutException:
                pass

    def _open_review_page(self, driver: webdriver.Edge) -> None:
        candidates = (
            "//a[@data-hook='see-all-reviews-link-foot']",
            "//a[@data-hook='see-all-reviews-link']",
            '//*[@id="reviews-medley-footer"]/div[2]/a',
            "//span[contains(@class,'see-all-reviews')]/ancestor::a",
            "//a[contains(@href, 'product-reviews')]",
        )
        last_error: Optional[Exception] = None
        for selector in candidates:
            try:
                if self._handle_login_prompt_if_present(driver):
                    return
                element = WebDriverWait(driver, 4).until(
                    EC.element_to_be_clickable((By.XPATH, selector))
                )
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
                try:
                    element.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", element)
                if self._handle_login_prompt_if_present(driver):
                    return
                self._wait_for_reviews(driver, timeout=10)
                return
            except (TimeoutException, NoSuchElementException) as exc:
                last_error = exc
                continue
        if self._navigate_to_reviews_direct(driver):
            return
        raise RuntimeError("Unable to locate the 'See all reviews' link on the product page.") from last_error

    def _handle_login_prompt_if_present(self, driver: webdriver.Edge) -> bool:
        if SKIP_LOGIN:
            return False

        email_locators = [
            (By.ID, "ap_email_login"),
            (By.ID, "ap_email"),
            (By.NAME, "email"),
        ]

        email_input = None
        for locator in email_locators:
            try:
                email_input = WebDriverWait(driver, 4).until(
                    EC.presence_of_element_located(locator)
                )
                break
            except TimeoutException:
                continue

        if not email_input:
            return False

        if not AMAZON_LOGIN_EMAIL:
            raise RuntimeError("SCRAPER_AMAZON_EMAIL must be set to handle the Amazon login prompt.")

        email_input.clear()
        email_input.send_keys(AMAZON_LOGIN_EMAIL)
        email_input.send_keys(Keys.ENTER)

        try:
            continue_button = WebDriverWait(driver, 2).until(
                EC.element_to_be_clickable((By.ID, "continue"))
            )
            continue_button.click()
        except TimeoutException:
            pass
        except NoSuchElementException:
            pass
        except Exception:
            pass

        wait_seconds = max(1.0, PASSKEY_MAX_WAIT_SECONDS)
        initial_wait = min(5.0, wait_seconds)
        print(f"Awaiting user passkey entry (initial wait {initial_wait:.0f}s)...")

        try:
            self._wait_for_reviews(driver, timeout=initial_wait)
            print("Passkey entry detected; continuing with scraping.")
            return True
        except TimeoutException:
            remaining = max(0.0, wait_seconds - initial_wait)
            page_still_loading = False
            try:
                ready_state = driver.execute_script("return document.readyState")
                page_still_loading = ready_state != "complete"
            except Exception:
                page_still_loading = False

            if page_still_loading:
                if remaining <= 0:
                    remaining = 2.0
                print(
                    f"Reviews still loading after {initial_wait:.0f}s; extending wait by {remaining:.0f}s."
                )
            else:
                if remaining <= 0:
                    raise RuntimeError(
                        "Passkey was not entered within the expected time; aborting scrape."
                    )
                print(
                    f"No reviews detected after {initial_wait:.0f}s; giving an additional {remaining:.0f}s to complete passkey."
                )

            try:
                self._wait_for_reviews(driver, timeout=remaining)
                print("Passkey entry detected during extended wait; continuing with scraping.")
                return True
            except TimeoutException as exc:
                raise RuntimeError(
                    f"Passkey was not entered within {initial_wait + remaining:.0f} seconds; aborting scrape."
                ) from exc

    def _navigate_to_reviews_direct(self, driver: webdriver.Edge) -> bool:
        asin = _extract_asin(self.product_url)
        if not asin:
            return False

        scheme = self._parsed_url.scheme or "https"
        netloc = self._parsed_url.netloc or "www.amazon.in"
        if "amazon." not in (netloc or ""):
            netloc = "www.amazon.in"

        review_url = f"{scheme}://{netloc}/product-reviews/{asin}"
        if review_url.rstrip('/') == self.product_url.rstrip('/'):
            return False

        driver.get(review_url)
        if self._handle_login_prompt_if_present(driver):
            return True
        try:
            self._wait_for_reviews(driver, timeout=10)
            return True
        except TimeoutException:
            return False

    def _wait_for_reviews(self, driver: webdriver.Edge, timeout: Optional[float] = None) -> None:
        wait_time = timeout or max(DEFAULT_SLEEP_SECONDS * 12, 6)
        WebDriverWait(driver, wait_time).until(
            EC.presence_of_all_elements_located((
                By.XPATH,
                "//li[@data-hook='review' and contains(@class,'review') and not(@id='RKLYO1WKC5EF2')]",
            ))
        )

    def _scrape_reviews(self, driver: webdriver.Edge) -> Dict[str, List[str]]:
        my_star_ratings: List[str] = []
        my_comments_title: List[str] = []
        my_actual_comment: List[str] = []
        my_review_date: List[str] = []
        my_check_verification: List[str] = []
        my_color: List[str] = []

        try:
            self._wait_for_reviews(driver, timeout=12)
        except TimeoutException:
            print("Timed out waiting for reviews to load.")

        page_number = 0
        loop_start = time.perf_counter()
        while True:
            page_number += 1

            star_ratings = driver.find_elements(
                By.XPATH,
                "//li[@data-hook='review' and @class='review aok-relative' and not(@id='RKLYO1WKC5EF2')]"
                "//i[@data-hook='review-star-rating']//span",
            )
            comments_title = driver.find_elements(
                By.XPATH,
                "//li[@data-hook='review' and @class='review aok-relative' and not(@id='RKLYO1WKC5EF2')]"
                "//a[@data-hook='review-title']"
                "//span[not(@class='a-icon-alt' or @class='a-letter-space' or @class='cr-translated-review-content aok-hidden')]",
            )
            actual_comment = driver.find_elements(
                By.XPATH,
                "//li[@data-hook='review' and @class='review aok-relative' and not(@id='RKLYO1WKC5EF2')]"
                "//span[@data-hook='review-body']",
            )
            review_date = driver.find_elements(
                By.XPATH,
                "//li[@data-hook='review' and @class='review aok-relative' and not(@id='RKLYO1WKC5EF2')]"
                "//span[@data-hook='review-date']",
            )
            check_verification = driver.find_elements(
                By.XPATH,
                "//li[@data-hook='review' and @class='review aok-relative' and not(@id='RKLYO1WKC5EF2')]"
                "//span[@data-hook='avp-badge']",
            )
            reviews = driver.find_elements(
                By.XPATH,
                "//li[@data-hook='review' and @class='review aok-relative' and not(@id='RKLYO1WKC5EF2')]",
            )

            try:
                for item in star_ratings:
                    my_star_ratings.append(item.get_attribute('innerHTML'))
            except NoSuchElementException:
                my_star_ratings.append("N/A")

            try:
                for item in comments_title:
                    my_comments_title.append(item.text)
            except NoSuchElementException:
                my_comments_title.append("N/A")

            try:
                for item in actual_comment:
                    my_actual_comment.append(item.text)
            except NoSuchElementException:
                my_actual_comment.append("N/A")

            try:
                for item in review_date:
                    my_review_date.append(item.text)
            except NoSuchElementException:
                my_review_date.append("N/A")

            try:
                for item in check_verification:
                    my_check_verification.append(item.text)
            except NoSuchElementException:
                my_check_verification.append("N/A")

            for review in reviews:
                try:
                    color_tag = review.find_element(By.XPATH, ".//a[@data-hook='format-strip']")
                    my_color.append(color_tag.text.strip() if color_tag else "NA")
                except NoSuchElementException:
                    my_color.append("NA")

            if self.max_reviews and len(my_actual_comment) >= self.max_reviews:
                target_length = min(len(my_actual_comment), self.max_reviews)
                my_star_ratings = my_star_ratings[:target_length]
                my_comments_title = my_comments_title[:target_length]
                my_actual_comment = my_actual_comment[:target_length]
                my_review_date = my_review_date[:target_length]
                my_check_verification = my_check_verification[:target_length]
                my_color = my_color[:target_length]
                break

            if self.max_duration and (time.perf_counter() - loop_start) >= self.max_duration:
                print("Reached configured scrape duration limit; stopping early.")
                break

            if page_number >= self.max_pages:
                break

            try:
                next_page_button = driver.find_element(By.XPATH, '//*[@id="cm_cr-pagination_bar"]/ul/li[@class="a-last"]/a')
                reference_review = reviews[0] if reviews else None
                driver.execute_script("arguments[0].click();", next_page_button)
                print(f"Clicked on the Next page button successfully! (page {page_number})")
                if reference_review:
                    try:
                        WebDriverWait(driver, 8).until(EC.staleness_of(reference_review))
                    except TimeoutException:
                        pass
                self._wait_for_reviews(driver, timeout=8)
            except NoSuchElementException:
                print("No more pages to navigate.")
                break

        return {
            "ratings": my_star_ratings,
            "titles": my_comments_title,
            "comments": my_actual_comment,
            "dates": my_review_date,
            "verification": my_check_verification,
            "colors": my_color,
        }

    def _export_to_csv(self, data: Dict[str, List[str]]) -> Path:
        csv_name = f"Reviews_{uuid.uuid4().hex}.csv"
        csv_path = self.output_dir / csv_name
        df = pd.DataFrame({
            "Ratings": data["ratings"],
            "Comments_Title": data["titles"],
            "Actual_Comment": data["comments"],
            "Review_Date_place": data["dates"],
            "Verified_or_Not?": data["verification"],
            "Product_Color": data["colors"],
        })
        df.to_csv(csv_path, index=True, header=True)
        print(f"Data saved to {csv_path}")
        return csv_path

    def _build_details(self, data: Dict[str, List[str]], csv_path: Path) -> List[Dict[str, Any]]:
        details: List[Dict[str, Any]] = []
        for idx, comment in enumerate(data["comments"]):
            body = (comment or "").strip()
            if not body:
                continue
            rating_text = data["ratings"][idx] if idx < len(data["ratings"]) else None
            verified_text = data["verification"][idx] if idx < len(data["verification"]) else ""
            detail = {
                "review_id": None,
                "title": (data["titles"][idx] or "").strip() if idx < len(data["titles"]) else None,
                "rating": _parse_rating_value(rating_text),
                "rating_text": rating_text,
                "author": None,
                "date": data["dates"][idx] if idx < len(data["dates"]) else None,
                "verified_purchase": "verified" in (verified_text or "").lower(),
                "helpful_votes": None,
                "images": [],
                "permalink": None,
                "variant": data["colors"][idx] if idx < len(data["colors"]) else None,
                "body": body,
                "source": "amazon",
                "csv_path": str(csv_path),
            }
            details.append(detail)
        return details


def run_manual_amazon_scraper(
    product_url: str,
    *,
    max_reviews: int = DEFAULT_MAX_REVIEWS,
    max_pages: int = DEFAULT_MAX_PAGES,
    output_dir: Optional[Path] = None,
    max_duration: float = DEFAULT_MAX_DURATION,
) -> Dict[str, Any]:
    """Execute the manual Selenium workflow and return scrape artefacts."""
    parsed = urlparse(product_url)
    if not parsed.scheme or "amazon" not in (parsed.netloc or ""):
        raise ValueError("This scraper only supports Amazon product URLs.")

    scraper = ManualAmazonScraper(
        product_url,
        max_pages=max_pages,
        max_reviews=max_reviews,
        output_dir=output_dir or DEFAULT_OUTPUT_DIR,
        max_duration=max_duration,
    )
    result = scraper.run()
    return {
        "reviews": result.reviews,
        "details": result.details,
        "csv_path": str(result.csv_path),
        "elapsed": result.elapsed,
    }


__all__ = [
    "run_manual_amazon_scraper",
    "DEFAULT_MAX_PAGES",
    "DEFAULT_MAX_REVIEWS",
    "DEFAULT_MAX_DURATION",
]
