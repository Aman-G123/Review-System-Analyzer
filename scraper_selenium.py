"""Selenium-powered review scraper for Amazon and Flipkart.

This module uses Microsoft Edge (Chromium) WebDriver via webdriver-manager to gather
product review text from Amazon and Flipkart pages. It is designed to run
headlessly by default and gracefully handle common dynamic content patterns such
as cookie banners, login prompts, and "Load more" buttons. If Selenium fails for
any reason, the caller will receive an empty list and can decide how to handle it.
"""
from __future__ import annotations

import os
import random
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set
from urllib.parse import urljoin, urlparse

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.microsoft import EdgeChromiumDriverManager

AMAZON_ASIN_PATTERNS = (
    r"/dp/([A-Z0-9]{10})",
    r"/gp/product/([A-Z0-9]{10})",
    r"/product/([A-Z0-9]{10})",
    r"asin=([A-Z0-9]{10})",
    r"/ASIN/([A-Z0-9]{10})",
)

AMAZON_REVIEW_CONTAINER_SELECTORS = (
    '#cmcr-reviewlist li[data-hook="review"]',
    'li[data-hook="review"]',
)

AMAZON_REVIEW_CONTAINER_XPATHS = (
    "//li[@data-hook='review' and contains(@class,'review') and contains(@class,'aok-relative')]",
    "//div[@data-hook='review' and contains(@class,'review')]",
)

AMAZON_REVIEW_SKIP_IDS = {"RKLYO1WKC5EF2"}

AMAZON_REVIEW_BODY_XPATHS = (
    ".//span[@data-hook='review-body']//span[not(contains(@class,'a-letter-space'))]",
    ".//span[@data-hook='review-body']",
    ".//div[@data-hook='review-body']//span",
)

AMAZON_REVIEW_TITLE_XPATHS = (
    ".//a[@data-hook='review-title']//span[not(contains(@class,'a-icon-alt') or contains(@class,'a-letter-space') or contains(@class,'cr-translated-review-content'))]",
    ".//a[@data-hook='review-title']",
    ".//span[@data-hook='review-title']",
)

AMAZON_REVIEW_RATING_XPATHS = (
    ".//i[@data-hook='review-star-rating']//span",
    ".//span[@data-hook='review-star-rating']",
    ".//i[contains(@class,'a-icon-star')]//span",
)

AMAZON_REVIEW_DATE_XPATHS = (
    ".//span[@data-hook='review-date']",
)

AMAZON_REVIEW_VERIFIED_XPATHS = (
    ".//span[@data-hook='avp-badge']",
    ".//span[@data-hook='verified-purchase-badge']",
    ".//span[@data-hook='avp-badge-text']",
)

AMAZON_REVIEW_HELPFUL_XPATHS = (
    ".//span[@data-hook='helpful-vote-statement']",
)

AMAZON_REVIEW_VARIANT_XPATHS = (
    ".//a[@data-hook='format-strip']",
)

AMAZON_REVIEW_IMAGE_XPATHS = (
    ".//img[@data-hook='review-image-tile']",
    ".//img[contains(@class,'review-image-tile')]",
)

AMAZON_REVIEW_BODY_SELECTORS = (
    'span[data-hook="review-body"] span:not(.a-letter-space)',
    'span[data-hook="review-body"]',
    'span[data-hook="review-body"] span',
)

AMAZON_REVIEW_SELECTORS = (
    # Legacy review containers that still appear on some locales
    'div[data-hook="review"] span[data-hook="review-body"] span',
    'div[data-hook="review"] [data-hook="review-body"]',
    'div[data-hook="review"] span.review-text-content',
    'div[data-hook="review"] span[data-hook="review-body"]',
    'div[data-hook="review"] .a-size-base.review-text',
    'div[data-hook="review"] .a-size-base.review-text-content',
    'div[data-hook="review"] .review-text-content span',
    'div[data-hook="review"] .a-expander-content.reviewText.review-text-content span',
    'div[data-hook="review"] div.review-data span',
    # Updated selectors matching 2024/2025 Amazon layouts
    'span[data-hook="review-body"] span',
    'div[data-hook="review-body"] span',
    '[data-hook="review-body"] span:not([class*="a-icon"])',
    '[data-hook="review-body"] span',
    'div[data-hook="review-body"]',
    'div.a-section span[data-hook="review-body"]',
    'span[data-hook="review-body"].a-size-base.review-text.review-text-content',
    'span[data-hook="review-body"].review-text-content',
    'span.cr-original-review-text',
    'div.cr-original-review-text',
    'span.a-size-base.review-text',
    'div.a-expander-content span',
    '.review-text span',
    '.reviewText span',
    '.reviewText',
    '.review-text-content span',
    '.review-item-content span',
    'div.a-section .a-size-base',
    'div[data-testid*="review"] span',
    'div[data-testid*="review"]',
    'div[class*="review-text"] span',
    'span[class*="review-text"]',
    'div[aria-label*="review"] span',
    '.review-content span',
)

FLIPKART_REVIEW_SELECTORS = (
    'div._16PBlm',
    'div.t-ZTKy',
    'div._1AtVbE div._27M-vq div._1AtVbE div._1YokD2 div._3LWZlK ~ div.t-ZTKy',
    'div[class*="review"]',
    'div[class*="comment"]',
)

FLIPKART_LOAD_MORE_SELECTORS = (
    'span._1BWGvX',
    'div._1AtVbE button._1BWGvX',
    'div._1kVynF button',
)

COOKIE_ACCEPT_SELECTORS = (
    '#sp-cc-accept',
    '#sp-cc-rejectall-link',
    'input#sp-cc-accept',
    'div#cookie-banner-modal button',
)

FLIPKART_POPUP_CLOSE_SELECTORS = (
    'button._2KpZ6l._2doB4z',
    'button._2KpZ6l._2HKlqd',
)

DEFAULT_MAX_PAGES = 3
DEFAULT_MAX_REVIEWS = 120
EDGE_DRIVER_EXECUTABLE = "msedgedriver.exe" if os.name == "nt" else "msedgedriver"
DEFAULT_DRIVER_DIRECTORIES = [
    Path(os.getenv("USERPROFILE", "")) / "Downloads" / "edgedriver_win64",
    Path(r"E:\DOWNLOADS\edgedriver_win64"),
]

USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
)


def is_amazon_url(url: str) -> bool:
    try:
        hostname = urlparse(url).hostname or ""
        return "amazon." in hostname.lower()
    except Exception:
        return False


def is_flipkart_url(url: str) -> bool:
    try:
        hostname = urlparse(url).hostname or ""
        return "flipkart." in hostname.lower()
    except Exception:
        return False


@dataclass
class SeleniumConfig:
    headless: bool = False
    page_load_timeout: int = 35
    implicit_wait: float = 1.5
    wait_timeout: int = 15

    @classmethod
    def from_env(cls) -> "SeleniumConfig":
        headless_env = os.getenv("SCRAPER_SELENIUM_HEADLESS", "0").lower()
        headless = headless_env in {"1", "true", "yes"}
        return cls(headless=headless)


def _resolve_edge_driver_path() -> str:
    env_candidates = [
        os.getenv("MS_EDGEDRIVER"),
        os.getenv("EDGEWEBDRIVER"),
        os.getenv("SCRAPER_EDGE_DRIVER"),
    ]

    for candidate in env_candidates:
        if not candidate:
            continue
        candidate_path = Path(candidate).expanduser()
        if candidate_path.is_dir():
            executable = candidate_path / EDGE_DRIVER_EXECUTABLE
        else:
            executable = candidate_path

        if executable.exists():
            print(f"[Selenium] Using Edge driver from {executable}")
            return str(executable)

    for directory in DEFAULT_DRIVER_DIRECTORIES:
        executable = directory / EDGE_DRIVER_EXECUTABLE
        if executable.exists():
            print(f"[Selenium] Using Edge driver from default location {executable}")
            return str(executable)

    try:
        return EdgeChromiumDriverManager().install()
    except Exception as exc:
        raise RuntimeError(
            "Could not download Edge WebDriver automatically. "
            "Download msedgedriver manually and set MS_EDGEDRIVER to its path."
        ) from exc


@contextmanager
def managed_driver(config: Optional[SeleniumConfig] = None) -> Iterable[WebDriver]:
    cfg = config or SeleniumConfig.from_env()

    options = webdriver.EdgeOptions()
    if cfg.headless:
        # "new" headless mode is more stable since Edge 109+
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--disable-notifications")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--log-level=3")
    options.add_experimental_option("excludeSwitches", ["enable-logging"])
    options.add_argument("--use-angle=swiftshader")
    options.add_argument("--enable-unsafe-swiftshader")
    options.add_argument("--lang=en-US")
    options.add_argument("--no-default-browser-check")
    options.add_argument(f"--user-agent={random.choice(USER_AGENTS)}")

    driver_path = _resolve_edge_driver_path()
    service = EdgeService(driver_path)

    driver = webdriver.Edge(service=service, options=options)
    try:
        driver.set_page_load_timeout(cfg.page_load_timeout)
        driver.implicitly_wait(cfg.implicit_wait)
        yield driver
    finally:
        try:
            driver.quit()
        except Exception:
            pass


class _ReviewCollector:
    def __init__(self, driver: WebDriver, config: Optional[SeleniumConfig] = None) -> None:
        self.driver = driver
        self.config = config or SeleniumConfig.from_env()
        self.wait = WebDriverWait(driver, self.config.wait_timeout)

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def collect(self, url: str, max_reviews: int, max_pages: int) -> List[Dict[str, Any]]:
        if is_amazon_url(url):
            return self._collect_amazon(url, max_reviews, max_pages)
        if is_flipkart_url(url):
            return self._collect_flipkart(url, max_reviews, max_pages)
        raise ValueError("Only Amazon and Flipkart URLs are supported by the Selenium scraper.")

    # ------------------------------------------------------------------
    # Amazon scraping helpers
    # ------------------------------------------------------------------
    def _collect_amazon(self, url: str, max_reviews: int, max_pages: int) -> List[Dict[str, Any]]:
        asin = _extract_asin(url)
        if not asin:
            print("[Selenium] Could not determine ASIN from URL; aborting Amazon Selenium scrape.")
            return []

        domain = urlparse(url).netloc
        base_review_url = f"https://{domain}/product-reviews/{asin}/"
        collected: List[Dict[str, Any]] = []
        seen_ids: Set[str] = set()
        seen_bodies: Set[str] = set()

        for page_number in range(1, max_pages + 1):
            review_url = f"{base_review_url}?pageNumber={page_number}"
            print(f"[Selenium] Navigating to Amazon review page: {review_url}")
            if not self._safe_get(review_url):
                break

            if self._is_bot_blocked():
                print("[Selenium] Amazon presented a bot check. Aborting Selenium scrape.")
                break

            self._wait_for_any_selector(
                AMAZON_REVIEW_CONTAINER_SELECTORS + AMAZON_REVIEW_SELECTORS,
                label="Amazon reviews",
            )
            self._accept_cookies_if_present()
            self._expand_all_amazon_reviews()
            self._progressive_scroll()

            page_reviews = self._extract_amazon_review_details()
            if not page_reviews:
                fallback_texts = self._extract_review_texts(AMAZON_REVIEW_SELECTORS)
                page_reviews = [
                    _build_basic_detail(text, source="amazon") for text in fallback_texts
                ]

            newly_added = _merge_review_details(
                collected,
                page_reviews,
                seen_ids,
                seen_bodies,
            )
            print(f"[Selenium] Amazon page {page_number} yielded {len(newly_added)} new reviews.")

            if len(collected) >= max_reviews:
                break

            if not self._go_to_next_amazon_page():
                # If no explicit pagination is found, rely on manual URL increments
                continue

        return collected[:max_reviews]

    def _accept_cookies_if_present(self) -> None:
        for selector in COOKIE_ACCEPT_SELECTORS:
            try:
                button = self.driver.find_element(By.CSS_SELECTOR, selector)
                if button.is_displayed():
                    button.click()
                    time.sleep(0.8)
                    print(f"[Selenium] Accepted cookies via selector: {selector}")
                    return
            except NoSuchElementException:
                continue
            except (ElementClickInterceptedException, ElementNotInteractableException):
                continue

    def _expand_all_amazon_reviews(self) -> None:
        expander_selectors = (
            'a[data-hook="review-title"]',
            'span[data-action="a-expander-toggle"]',
            'i[data-action="a-expander-toggle"]',
            'a[data-hook="see-all-reviews-link-foot"]',
            'span.a-expander-prompt',
        )
        for selector in expander_selectors:
            elements = self.driver.find_elements(By.CSS_SELECTOR, selector)
            for element in elements:
                try:
                    if element.is_displayed():
                        element.click()
                        time.sleep(0.3)
                except (ElementClickInterceptedException, ElementNotInteractableException, StaleElementReferenceException):
                    continue

    def _go_to_next_amazon_page(self) -> bool:
        pagination_selectors = (
            'li.a-last a',
            'ul.a-pagination li.a-last a',
            'a[data-hook="pagination-bar-link"]',
        )
        for selector in pagination_selectors:
            try:
                element = self.driver.find_element(By.CSS_SELECTOR, selector)
                if element.is_enabled() and element.is_displayed():
                    href = element.get_attribute("href")
                    if href:
                        print(f"[Selenium] Following Amazon pagination link: {href}")
                        return self._safe_get(href)
                    element.click()
                    time.sleep(1)
                    return True
            except NoSuchElementException:
                continue
            except (ElementClickInterceptedException, ElementNotInteractableException):
                continue
        return False

    # ------------------------------------------------------------------
    # Flipkart scraping helpers
    # ------------------------------------------------------------------
    def _collect_flipkart(self, url: str, max_reviews: int, max_pages: int) -> List[Dict[str, Any]]:
        collected: List[Dict[str, Any]] = []
        seen_ids: Set[str] = set()
        seen_bodies: Set[str] = set()

        if not self._safe_get(url):
            return collected

        if self._is_bot_blocked():
            print("[Selenium] Flipkart presented a bot check. Aborting Selenium scrape.")
            return collected

        self._close_flipkart_login_popup()
        self._wait_for_any_selector(FLIPKART_REVIEW_SELECTORS, label="Flipkart reviews")
        self._progressive_scroll()

        # Try to navigate to dedicated review pages if present
        review_links = self._find_flipkart_review_links()
        pages_to_visit = review_links[:max_pages] if review_links else [url]

        for index, review_page in enumerate(pages_to_visit, start=1):
            if index > 1:
                print(f"[Selenium] Navigating to Flipkart review page: {review_page}")
                if not self._safe_get(review_page):
                    continue
                self._close_flipkart_login_popup()
                if self._is_bot_blocked():
                    print("[Selenium] Flipkart presented a bot check on review page. Aborting.")
                    break

            self._expand_all_flipkart_reviews()
            self._progressive_scroll()

            page_texts = self._extract_review_texts(FLIPKART_REVIEW_SELECTORS)
            page_reviews = [_build_basic_detail(text, source="flipkart") for text in page_texts]
            newly_added = _merge_review_details(collected, page_reviews, seen_ids, seen_bodies)
            print(f"[Selenium] Flipkart page {index} yielded {len(newly_added)} new reviews.")

            if len(collected) >= max_reviews:
                break

        return collected[:max_reviews]

    def _wait_for_any_selector(self, selectors: Iterable[str], label: str = "elements") -> None:
        try:
            self.wait.until(
                lambda driver: any(driver.find_elements(By.CSS_SELECTOR, selector) for selector in selectors)
            )
            print(f"[Selenium] Detected {label} on page")
        except TimeoutException:
            print(f"[Selenium] Timeout waiting for {label} to appear")

    def _close_flipkart_login_popup(self) -> None:
        for selector in FLIPKART_POPUP_CLOSE_SELECTORS:
            try:
                button = self.driver.find_element(By.CSS_SELECTOR, selector)
                if button.is_displayed():
                    button.click()
                    time.sleep(0.2)
                    print(f"[Selenium] Closed Flipkart login popup via selector: {selector}")
                    return
            except NoSuchElementException:
                continue
            except (ElementClickInterceptedException, ElementNotInteractableException):
                continue

    def _find_flipkart_review_links(self) -> List[str]:
        anchors = self.driver.find_elements(By.CSS_SELECTOR, 'a[href*="/product-reviews/"]')
        unique_links: List[str] = []
        seen: Set[str] = set()
        for anchor in anchors:
            href = anchor.get_attribute("href")
            if href and "review" in href.lower() and href not in seen:
                unique_links.append(href)
                seen.add(href)
        if unique_links:
            print(f"[Selenium] Found {len(unique_links)} Flipkart review links.")
        return unique_links

    def _expand_all_flipkart_reviews(self) -> None:
        for selector in FLIPKART_LOAD_MORE_SELECTORS:
            buttons = self.driver.find_elements(By.CSS_SELECTOR, selector)
            for button in buttons:
                try:
                    if button.is_displayed():
                        self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
                        time.sleep(0.1)
                        button.click()
                        time.sleep(0.3)
                except (ElementClickInterceptedException, ElementNotInteractableException, StaleElementReferenceException):
                    continue

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------
    def _safe_get(self, url: str) -> bool:
        try:
            self.driver.get(url)
            self.wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            return True
        except TimeoutException:
            print(f"[Selenium] Timeout while loading {url}")
            return False
        except WebDriverException as exc:
            print(f"[Selenium] WebDriver error while loading {url}: {exc}")
            return False

    def _is_bot_blocked(self) -> bool:
        try:
            page_source = self.driver.page_source.lower()
        except Exception:
            return False

        block_indicators = (
            "captcha",
            "robot check",
            "enter the characters",
            "verify you are a human",
            "type the characters",
            "sorry, we just need to make sure you're not a robot",
        )
        blocked = any(indicator in page_source for indicator in block_indicators)
        if blocked:
            print("[Selenium] Bot detection triggered by the target site.")
        return blocked

    def _progressive_scroll(self, steps: int = 8, delay: float = 0.6) -> None:
        last_height = 0
        for _ in range(steps):
            self.driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(delay)
            new_height = self.driver.execute_script("return document.body.scrollHeight")
            if new_height == last_height:
                break
            last_height = new_height

    def _extract_review_texts(self, selectors: Iterable[str]) -> List[str]:
        reviews: List[str] = []
        for selector in selectors:
            elements = self.driver.find_elements(By.CSS_SELECTOR, selector)
            for element in elements:
                try:
                    text = element.text.strip()
                except StaleElementReferenceException:
                    continue
                if _looks_like_review(text):
                    cleaned = _clean_review_text(text)
                    reviews.append(cleaned)
        return reviews

    def _extract_amazon_review_details(self) -> List[Dict[str, Any]]:
        containers: List = []

        # Try CSS selectors first for speed
        for selector in AMAZON_REVIEW_CONTAINER_SELECTORS:
            containers = self.driver.find_elements(By.CSS_SELECTOR, selector)
            if containers:
                break

        # Fallback to XPath selectors if CSS lookup fails
        if not containers:
            for xpath in AMAZON_REVIEW_CONTAINER_XPATHS:
                containers = self.driver.find_elements(By.XPATH, xpath)
                if containers:
                    break

        if not containers:
            return []

        review_details: List[Dict[str, Any]] = []
        for container in containers:
            skip_id = (container.get_attribute("id") or "").strip()
            if skip_id and skip_id in AMAZON_REVIEW_SKIP_IDS:
                continue

            try:
                body = self._extract_amazon_review_body(container)
            except StaleElementReferenceException:
                continue

            if not body:
                try:
                    body = self._first_text_xpath(container, AMAZON_REVIEW_BODY_XPATHS)
                except StaleElementReferenceException:
                    body = None

            if not body:
                continue

            review_id = container.get_attribute("data-review-id") or container.get_attribute("id")
            title = self._first_text_xpath(container, AMAZON_REVIEW_TITLE_XPATHS) or self._first_text(
                container,
                (
                    'a[data-hook="review-title"] span',
                    'a[data-hook="review-title"]',
                    'span[data-hook="review-title"]',
                ),
            )

            rating_text = self._first_text_xpath(container, AMAZON_REVIEW_RATING_XPATHS) or self._first_text(
                container,
                (
                    'i[data-hook="review-star-rating"] span',
                    'span[data-hook="review-star-rating"]',
                    'i.a-icon-star span',
                ),
            )
            rating = _parse_rating_value(rating_text)

            author = self._first_text(
                container,
                (
                    'span.a-profile-name',
                    'div.a-profile-content span',
                ),
            )

            review_date = self._first_text_xpath(container, AMAZON_REVIEW_DATE_XPATHS) or self._first_text(
                container,
                ('span[data-hook="review-date"]',),
            )

            verified_purchase = bool(
                self._first_text_xpath(
                    container,
                    AMAZON_REVIEW_VERIFIED_XPATHS,
                    match_contains="verified purchase",
                )
                or self._first_text(
                    container,
                    (
                        'span[data-hook="avp-badge"]',
                        'span[data-hook="verified-purchase-badge"]',
                        'span[data-hook="avp-badge-text"]',
                    ),
                    match_contains="verified purchase",
                )
            )

            helpful_votes = _parse_helpful_votes(
                self._first_text_xpath(container, AMAZON_REVIEW_HELPFUL_XPATHS)
                or self._first_text(container, ('span[data-hook="helpful-vote-statement"]',))
            )

            variant = self._first_text_xpath(container, AMAZON_REVIEW_VARIANT_XPATHS)

            review_images: List[str] = []
            for xpath in AMAZON_REVIEW_IMAGE_XPATHS:
                try:
                    image_elements = container.find_elements(By.XPATH, xpath)
                except StaleElementReferenceException:
                    continue
                for image in image_elements:
                    try:
                        src = image.get_attribute("src") or image.get_attribute("data-src")
                    except StaleElementReferenceException:
                        continue
                    if src and src not in review_images:
                        review_images.append(src)
                if review_images:
                    break

            permalink = None
            try:
                link_element = container.find_element(By.CSS_SELECTOR, 'a[data-hook="review-title"]')
                href = link_element.get_attribute("href") if link_element else None
                if href:
                    permalink = urljoin(self.driver.current_url, href)
            except NoSuchElementException:
                pass
            except StaleElementReferenceException:
                pass

            detail = _build_basic_detail(
                body,
                source="amazon",
                review_id=review_id,
                title=title,
                rating=rating,
                rating_text=rating_text,
                author=author,
                date=review_date,
                verified_purchase=verified_purchase,
                helpful_votes=helpful_votes,
                images=review_images,
                permalink=permalink,
                variant=variant,
            )
            review_details.append(detail)

        return review_details

    def _extract_amazon_review_body(self, container) -> Optional[str]:
        for body_selector in AMAZON_REVIEW_BODY_SELECTORS:
            elements = container.find_elements(By.CSS_SELECTOR, body_selector)
            if not elements:
                continue

            for element in elements:
                try:
                    class_attr = element.get_attribute("class") or ""
                    if "a-letter-space" in class_attr.split():
                        continue
                    text = element.text.strip()
                except StaleElementReferenceException:
                    continue

                if not _looks_like_review(text):
                    continue

                return _clean_review_text(text)

        return None

    def _first_text(
        self,
        context,
        selectors: Iterable[str],
        *,
        match_contains: Optional[str] = None,
    ) -> Optional[str]:
        for selector in selectors:
            try:
                elements = context.find_elements(By.CSS_SELECTOR, selector)
            except StaleElementReferenceException:
                continue
            if not elements:
                continue

            for element in elements:
                try:
                    text = element.text.strip()
                except StaleElementReferenceException:
                    continue
                if not text:
                    continue
                if match_contains and match_contains.lower() not in text.lower():
                    continue
                return text

        return None

    def _first_text_xpath(
        self,
        context,
        xpaths: Iterable[str],
        *,
        match_contains: Optional[str] = None,
    ) -> Optional[str]:
        for xpath in xpaths:
            try:
                elements = context.find_elements(By.XPATH, xpath)
            except StaleElementReferenceException:
                continue
            if not elements:
                continue

            for element in elements:
                try:
                    text = element.text.strip()
                    if not text:
                        for attribute in ("innerText", "textContent", "innerHTML"):
                            candidate = element.get_attribute(attribute)
                            if candidate and candidate.strip():
                                text = candidate.strip()
                                break
                except StaleElementReferenceException:
                    continue
                if not text:
                    continue
                if match_contains and match_contains.lower() not in text.lower():
                    continue
                return text

        return None


def _extract_asin(url: str) -> Optional[str]:
    for pattern in AMAZON_ASIN_PATTERNS:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def _looks_like_review(text: Optional[str]) -> bool:
    if not text:
        return False
    text = text.strip()
    if len(text) < 30:
        return False
    blacklist = ("verified purchase", "see more", "read more", "helpful", "report", "images")
    lowered = text.lower()
    return not any(token in lowered for token in blacklist)


def _clean_review_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text)
    return cleaned.strip()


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


def _parse_helpful_votes(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    match = re.search(r"([0-9,]+)", text)
    if not match:
        if "one" in text.lower():
            return 1
        return None
    digits = match.group(1).replace(",", "")
    try:
        return int(digits)
    except ValueError:
        return None


def _merge_review_details(
    target: List[Dict[str, Any]],
    incoming: Iterable[Dict[str, Any]],
    seen_ids: Set[str],
    seen_bodies: Set[str],
) -> List[Dict[str, Any]]:
    newly_added: List[Dict[str, Any]] = []
    for review in incoming:
        body = (review.get("body") or "").strip()
        review_id = review.get("review_id")

        if review_id and review_id in seen_ids:
            continue
        if review_id:
            seen_ids.add(review_id)

        if body and body in seen_bodies:
            continue
        if body:
            seen_bodies.add(body)

        target.append(review)
        newly_added.append(review)

    return newly_added


def _build_basic_detail(
    body: Optional[str],
    *,
    source: str,
    review_id: Optional[str] = None,
    title: Optional[str] = None,
    rating: Optional[float] = None,
    rating_text: Optional[str] = None,
    author: Optional[str] = None,
    date: Optional[str] = None,
    verified_purchase: bool = False,
    helpful_votes: Optional[int] = None,
    images: Optional[List[str]] = None,
    permalink: Optional[str] = None,
    variant: Optional[str] = None,
) -> Dict[str, Any]:
    normalised_body = _clean_review_text(body or "") if body else ""
    return {
        "review_id": review_id,
        "title": title,
        "rating": rating,
        "rating_text": rating_text,
        "author": author,
        "date": date,
        "verified_purchase": bool(verified_purchase),
        "helpful_votes": helpful_votes,
        "images": images or [],
        "permalink": permalink,
        "variant": variant,
        "body": normalised_body,
        "source": source,
    }


def scrape_reviews_with_selenium(
    url: str,
    max_reviews: int = DEFAULT_MAX_REVIEWS,
    max_pages: int = DEFAULT_MAX_PAGES,
    config: Optional[SeleniumConfig] = None,
) -> List[Dict[str, Any]]:
    """Fetch reviews using Selenium. Returns an empty list on failure."""
    cfg = config or SeleniumConfig.from_env()
    try:
        with managed_driver(cfg) as driver:
            collector = _ReviewCollector(driver, cfg)
            reviews = collector.collect(url, max_reviews=max_reviews, max_pages=max_pages)
            print(f"[Selenium] Total reviews collected: {len(reviews)}")
            return reviews
    except ValueError as exc:
        print(f"[Selenium] {exc}")
    except RuntimeError as exc:
        print(f"[Selenium] Driver setup failed: {exc}")
    except WebDriverException as exc:
        print(f"[Selenium] Failed to initialise Edge driver: {exc}")
    except Exception as exc:
        print(f"[Selenium] Unexpected scraping error: {exc}")
    return []


__all__ = [
    "scrape_reviews_with_selenium",
    "is_amazon_url",
    "is_flipkart_url",
    "SeleniumConfig",
]
