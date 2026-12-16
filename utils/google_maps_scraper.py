"""
Google Maps Result Scraper
==========================

Purpose:
    Drive one Chrome session through Google Maps results and extract business
    details, including public contact data found on company websites.

Pipeline:
    maps.py -> threading_controller.py -> google_maps_scraper.py
            -> output_files_formats.py -> google_maps_data.*

Input:
    One search query plus browser, timeout, result-limit, and output settings.

Output:
    Dictionaries of business fields, source query, and conservative geographic
    metadata passed to the selected CSV, JSON, or Excel writer.
"""

from selenium.common.exceptions import (TimeoutException, NoSuchElementException, StaleElementReferenceException,
                                        NoSuchWindowException)
from utils.output_files_formats import CSVCreator, XLSXCreator, JSONCreator
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait
from utils.web_site_scraper import PatternScrapper
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.by import By
import undetected_chromedriver as uc
from utils.pprints import PPrints
from utils.geography import resolve_maps_geography
from threading import Lock, Event
from subprocess import check_output, DEVNULL
from platform import system as platform_system
from time import time, sleep
from random import uniform
from os import makedirs
from enum import Enum
import re
from urllib.parse import parse_qs, urlsplit
from utils.known_companies import KnownCompanies, identities_for
from utils.discovery_timestamps import discovery_timestamp
from utils.run_acceptance_budget import RunAcceptanceBudget
from company_registry.discovery_adapter import RegistryUnavailableError
from company_registry.maps_authoritative import maps_observation
from job_search.network import (
    NetworkPauseExceeded, NetworkProtectionRelay, TargetSiteNetworkError,
    classify_network_error,
)


class MapsReadiness(str, Enum):
    READY_RESULTS = "READY_RESULTS"
    NO_RESULTS_CONFIRMED = "NO_RESULTS_CONFIRMED"
    VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    SEARCH_PAGE_NOT_READY = "SEARCH_PAGE_NOT_READY"
    NETWORK_DEGRADED = "NETWORK_DEGRADED"
    TIMEOUT = "TIMEOUT"


class MapsQueryState(str, Enum):
    COMPLETED = "COMPLETED"
    NO_RESULTS = "NO_RESULTS"
    VERIFICATION_ABORTED = "VERIFICATION_ABORTED"
    CONSENT_ABORTED = "CONSENT_ABORTED"
    NETWORK_INTERRUPTED = "NETWORK_INTERRUPTED"
    SEARCH_TIMEOUT = "SEARCH_TIMEOUT"
    FAILED = "FAILED"


class MapsManualAbort(RuntimeError):
    def __init__(self, terminal_state: MapsQueryState):
        super().__init__(terminal_state.value)
        self.terminal_state = terminal_state


class GoogleMaps:
    """
    Extract business records from Google Maps and persist each completed batch.

    Attributes:
        _maps_url (str): The base URL for Google Maps.
        _finger_print_defender_ext (str): Path to the fingerprint defender browser extension.

    Methods:
        __init__(self, driver_path, unavailable_text, headless, wait_time, suggested_ext,
                 output_path, verbose, print_lock, result_range, stop_event):
            Initialize the GoogleMaps scraper instance.

        is_path_available(self):
            Check if the output directory exists and create it if not.

        create_chrome_driver(self):
            Create and configure a Chrome WebDriver instance.

        load_url(self, driver, url):
            Load a URL in the given WebDriver instance.

        search_query(self, query):
            Perform a search query on Google Maps.

        validate_result_link(self, result, driver):
            Validate and process a search result link.

        get_cover_image(self):
            Get the cover image source URL from a search result.

        get_title(self, driver):
            Get the title of a search result card.

        get_rating_in_card(self, driver):
            Get the rating of a search result card.

        get_privacy_price(self, driver):
            Get the privacy price of a search result card.

        get_category(self, driver):
            Get the category of a search result card.

        get_address(self, driver):
            Get the address of a search result card.

        get_working_hours(self, driver):
            Get the working hours of a search result card.

        get_menu_link(self, driver):
            Get the menu link of a search result card.

        get_website_link(self, driver):
            Get the website link of a search result card.

        get_phone_number(self, driver):
            Get the phone number of a search result card.

        get_related_images_list(self, driver):
            Get the related images list of a search result card.

        get_about_description(self, driver):
            Get the description of a search result card.

        reset_driver_for_next_run(self, result, driver):
            Reset the driver to its main window after processing a search result.

        scroll_to_the_end_event(self, driver):
            Scroll to the end of search results and collect them.

        _scrape_result_and_store(self, driver, mode, result, query, results_indices):
            Scrape and store data from a search result.

        start_scrapper(self, query):
            Start the scraping process for a given query.
    """

    # -----------------------------------------------------------------------
    # GOOGLE MAPS BROWSER CONFIGURATION
    # -----------------------------------------------------------------------
    # hl=en forces the English UI so the aria-label/text-based selectors used below
    # (hours, about, cover photo, price) resolve regardless of the visitor's region.
    _maps_url = "https://www.google.com/maps?hl=en"
    _result_anchor_selector = (
        "div[role='feed'] a[href*='/maps/'], "
        "a[href*='/maps/place/'], "
        "a.hfpxzc[href*='/maps/']"
    )
    _finger_print_defender_ext = "./extensions/finger_print_defender.crx"

    def __init__(self, unavailable_text: str = "Not Available", output_format: str = "CSV",
                 headless: bool = False,
                 wait_time: int = 15, suggested_ext: list = None,
                 output_path: str = "./OUTPUT_FILES", verbose: bool = True,
                 print_lock: Lock = None, result_range: int = None,
                 stop_event: Event = Event(),
                 scroll_minutes: int = 1,
                 incremental: bool = False,
                 known_companies: KnownCompanies = None,
                 summary: dict = None,
                 summary_lock: Lock = None,
                 low_resource: bool = False,
                 record_sink=None,
                 network_relay=None,
                 input_function=None,
                 readiness_delays=(5, 10, 15),
                 sleep_function=None,
                 shadow_observer=None,
                 acceptance_budget=None,
                 known_companies_dir="./CSV_FILES",
                 allow_empty_known_companies=False,
                 authoritative_session=None,
                 visit_company_websites: bool = False,
                 ) -> None:
        """
        Initialize the GoogleMaps scraper instance.
            :param unavailable_text: Placeholder text for unavailable data.
            :param output_format: Format for storing output data.
            :param headless: If True, run the browser in headless mode.
            :param wait_time: Maximum wait time for WebDriverWait.
            :param suggested_ext: List of suggested file extensions to search for on websites.
            :param output_path: Path to the directory where output files will be stored.
            :param verbose: If True, print detailed status messages.
            :param print_lock: A threading.Lock instance for synchronized printing.
            :param result_range: Limit the number of results to be scraped.
            :param stop_event: A threading.Event instance for stopping the scraping process.
        """

        if suggested_ext is None:
            suggested_ext = []
        if suggested_ext and not visit_company_websites:
            raise ValueError(
                "suggested_ext requires explicit website enrichment enablement"
            )

        self._unavailable_text = unavailable_text
        self._headless = headless
        self._wait_time = wait_time
        self._wait = None
        self._main_handler = None
        self._suggested_ext = suggested_ext
        self._visit_company_websites = bool(visit_company_websites)
        self._output_path = output_path
        self._verbose = verbose
        self._results_range = result_range
        print_lock = print_lock or Lock()
        self._thread_lock = print_lock
        self.__output_format = output_format
        self._scroll_minutes = scroll_minutes
        self._incremental = incremental
        self._authoritative_session = authoritative_session
        self._authoritative = authoritative_session is not None
        self._current_query_index = None
        self._current_query_spec = None
        self._known_companies = known_companies
        if incremental and not self._authoritative and self._known_companies is None:
            self._known_companies = KnownCompanies.from_directory(
                known_companies_dir,
                require_nonempty=not allow_empty_known_companies,
            )
        self._summary = summary
        self._summary_lock = summary_lock or Lock()
        self._inspection_limit = (
            max(100, result_range * 10)
            if (incremental or self._authoritative) and result_range is not None
            else result_range
        )
        self._pending_identity = None
        self._low_resource = low_resource
        self._record_sink = record_sink
        self._network_relay = network_relay or NetworkProtectionRelay(enabled=True)
        self._input_function = input_function or input
        self._readiness_delays = tuple(readiness_delays)
        self._sleep_function = sleep_function or sleep
        self._shadow_observer = shadow_observer
        self._acceptance_budget = (
            acceptance_budget
            if acceptance_budget is not None
            else RunAcceptanceBudget(result_range)
        )
        self._pending_budget_reservation = None
        self._driver = None
        self._browser_instances_created = 0
        self._browser_instances_recreated = 0
        self._maps_tabs_opened = 0
        self._maps_tabs_closed = 0
        self._collection_counters = {
            "search_results_found": 0,
            "place_urls_extracted": 0,
            "search_page_urls_rejected": 0,
            "individual_place_urls_accepted": 0,
            "detail_pages_opened": 0,
            "companies_persisted": 0,
            "maps_readiness_retries": 0,
            "maps_verification_prompts": 0,
            "maps_search_not_ready": 0,
            "maps_no_results_confirmed": 0,
            "maps_queries_completed": 0,
            "maps_queries_blocked": 0,
        }

        self._query_states = []

        self._web_pattern_scraper = None
        if self._visit_company_websites:
            self._web_pattern_scraper = PatternScrapper(
                wait_time=self._wait_time,
                verbose=self._verbose,
                timing_callback=(
                    self._authoritative_session.record_runtime_diagnostic
                    if self._authoritative_session is not None else None
                ),
            )
        if self.__output_format.lower() == "json":
            self._file_creator = JSONCreator(file_lock=print_lock, output_path=output_path)
        elif self.__output_format.lower() == "excel":
            self._file_creator = XLSXCreator(file_lock=print_lock, output_path=output_path)
        else:
            self._file_creator = CSVCreator(file_lock=print_lock, output_path=output_path)
        self._print = PPrints(print_lock=print_lock)
        self._stop_event = stop_event
        self.__mode = "headless" if self._headless else "windowed"

        # Create a path if not available
        self.is_path_available()

    def _observe_shadow(self, row, duplicate_kind="", query=""):
        """Submit passive telemetry without ever affecting scraper behavior."""
        if self._shadow_observer is None:
            return None
        try:
            return self._shadow_observer.observe(
                dict(row), duplicate_kind=duplicate_kind, query=query,
            )
        except BaseException:
            return None

    def is_path_available(self) -> None:
        """
        Check if the output directory exists and create it if not.
        """

        # exist_ok prevents a race when multiple worker threads create the
        # output directory at the same time (it raised FileExistsError before).
        makedirs(self._output_path, exist_ok=True)

    @staticmethod
    def detect_chrome_major_version() -> int:
        """
        Detect the installed Chrome/Chromium major version so undetected-chromedriver
        downloads a matching driver instead of the latest one. Without this, uc defaults
        to the newest driver and fails with "This version of ChromeDriver only supports
        Chrome version N" when the installed browser is older.
            :return: The Chrome major version, or 0 (uc's auto/latest) if it can't be found.
        """

        try:
            chrome_path = uc.find_chrome_executable()
            if not chrome_path:
                return 0
            if platform_system().lower() == "windows":
                # chrome.exe does not print --version to stdout on Windows.
                command = ["powershell", "-NoProfile", "-Command",
                           f"(Get-Item '{chrome_path}').VersionInfo.ProductVersion"]
            else:
                command = [chrome_path, "--version"]
            output = check_output(command, stderr=DEVNULL).decode("utf-8", "ignore")
            match = re.search(r"(\d+)\.", output)
            return int(match.group(1)) if match else 0
        except Exception as e:
            _ = e
            return 0

    def create_chrome_driver(self) -> WebDriver:
        """
        Create and configure a Chrome WebDriver instance.
            :return: A configured Chrome WebDriver instance.
        """

        options = uc.ChromeOptions()
        options.add_argument(argument='--title=Developer - Google Maps Scraper')
        options.add_argument(argument='--disable-popup-blocking')
        if self._low_resource:
            self.configure_low_resource_options(options)
        options.add_extension(extension=self._finger_print_defender_ext)
        chrome_version = self.detect_chrome_major_version()
        driver = uc.Chrome(options=options, headless=self._headless, use_subprocess=False,
                           version_main=chrome_version or None)
        if self._low_resource:
            self.apply_low_resource_blocking(driver)
        self._wait = WebDriverWait(driver, self._wait_time, ignored_exceptions=(NoSuchElementException,
                                                                                StaleElementReferenceException))
        return driver

    @staticmethod
    def configure_low_resource_options(options) -> None:
        """Apply conservative settings without disabling Maps JavaScript or CSS."""
        for argument in (
            "--disable-background-networking",
            "--disable-default-apps",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-notifications",
            "--autoplay-policy=user-gesture-required",
        ):
            options.add_argument(argument)
        options.add_experimental_option("prefs", {
            "profile.default_content_setting_values.notifications": 2,
        })

    @staticmethod
    def apply_low_resource_blocking(driver) -> None:
        """Block font and video payloads while retaining DOM, JavaScript, and CSS."""
        try:
            driver.execute_cdp_cmd("Network.enable", {})
            driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": [
                "*.woff", "*.woff2", "*.ttf", "*.otf",
                "*.mp4", "*.webm", "*.avi", "*.mov",
            ]})
        except Exception:
            # Older Chrome/driver combinations may not expose CDP. Scraping is
            # still correct; the optional byte-saving layer is simply skipped.
            pass

    def get_or_create_driver(self):
        """Return this worker's single long-lived browser instance."""
        if self._driver is None:
            self._driver = self.create_chrome_driver()
            if self._browser_instances_created:
                self._browser_instances_recreated += 1
            self._browser_instances_created += 1
        return self._driver

    def quit_driver(self):
        """Quit the full Chrome/Chromedriver process tree owned by this worker."""
        driver, self._driver = self._driver, None
        self._wait = None
        self._main_handler = None
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass

    def resource_metrics(self):
        website_tabs_opened = (
            self._web_pattern_scraper.temporary_tabs_opened
            if self._web_pattern_scraper is not None else 0
        )
        website_tabs_closed = (
            self._web_pattern_scraper.temporary_tabs_closed
            if self._web_pattern_scraper is not None else 0
        )
        return {
            "browser_instances_created": self._browser_instances_created,
            "browser_instances_recreated": self._browser_instances_recreated,
            "temporary_tabs_opened": (
                self._maps_tabs_opened
                + website_tabs_opened
            ),
            "temporary_tabs_closed": (
                self._maps_tabs_closed
                + website_tabs_closed
            ),
            **self._collection_counters,
        }

    def query_states(self) -> list[dict]:
        """Return terminal state records for queries handled by this worker."""
        return [dict(item) for item in self._query_states]

    def close_extra_tabs(self, driver) -> None:
        """Close every non-Maps handle and restore the Maps window."""
        try:
            handles = list(driver.window_handles)
        except Exception:
            return
        for handle in handles:
            if handle == self._main_handler:
                continue
            try:
                driver.switch_to.window(handle)
                driver.close()
                self._maps_tabs_closed += 1
            except Exception:
                pass
        try:
            if self._main_handler in driver.window_handles:
                driver.switch_to.window(self._main_handler)
        except Exception:
            pass

    @staticmethod
    def load_url(driver: WebDriver, url: str) -> None:
        """
        Load a URL in the given WebDriver instance.
            :param driver: The WebDriver instance.
            :param url: The URL to load.
        """
        driver.get(url)

    def search_query(self, query: str) -> None:
        """
        Perform a search query on Google Maps.
            :param query: The search query to perform.
        """
        # Google Maps replaced id="searchboxinput" with a combobox <input name="q">
        # that has a dynamic id. Accept both so old and new layouts work.
        search_box = self._wait.until(EC.element_to_be_clickable(
            (By.CSS_SELECTOR, "input#searchboxinput, input[name='q'], input[role='combobox']")))
        search_box.click()
        search_box.send_keys(query)
        search_box.send_keys(Keys.RETURN)

    def validate_result_link(self, result: any, driver: WebDriver) -> tuple[str, str, str]:
        """
        Validate and process a search result link.
            :param result: The search result link element.
            :param driver: The WebDriver instance.
            :return: A tuple containing latitude, longitude, and the link.
        """

        if result != "continue":
            get_link = self._result_url(result)
            if not self.is_individual_place_url(get_link):
                if self.is_search_page_url(get_link):
                    self._collection_counters["search_page_urls_rejected"] += 1
                raise ValueError(f"not an individual Google Maps place URL: {get_link}")
            # Pass the href as an argument so a URL containing quotes can't break the script.
            driver.execute_script('window.open(arguments[0], "_blank");', get_link)
            self._maps_tabs_opened += 1
            self._collection_counters["detail_pages_opened"] += 1
            driver.switch_to.window(driver.window_handles[-1])
        else:
            get_link = None

        try:
            self._wait.until(EC.url_contains("@"))
            lat_lng = driver.current_url.split("@")[1].split(",")[:2]
        except Exception as e:
            _ = e
            lat_lng = [self._unavailable_text, self._unavailable_text]

        # Single-place ('continue') flow: capture the canonical URL only after the
        # redirect to the place page has settled.
        if get_link is None:
            get_link = driver.current_url

        return lat_lng[0], lat_lng[1], get_link

    @staticmethod
    def _result_url(result) -> str:
        if isinstance(result, str):
            return result.strip()
        return str(result.get_attribute("href") or "").strip()

    @staticmethod
    def is_search_page_url(value: str) -> bool:
        path = urlsplit(str(value or "")).path.casefold()
        return "/maps/search/" in path

    @staticmethod
    def is_individual_place_url(value: str) -> bool:
        """Accept individual place links while rejecting result/search pages."""
        parsed = urlsplit(str(value or "").strip())
        path = parsed.path.casefold()
        if "/maps/search/" in path:
            return False
        if "/maps/place/" in path:
            return True
        if "/maps" not in path:
            return False
        query = parse_qs(parsed.query)
        return any(query.get(key) for key in ("cid", "place_id", "query_place_id"))

    def _result_anchors(self, driver) -> list:
        return driver.find_elements(By.CSS_SELECTOR, self._result_anchor_selector)

    @staticmethod
    def _safe_find_elements(driver, selector: str) -> list:
        try:
            return list(driver.find_elements(By.CSS_SELECTOR, selector))
        except Exception:
            return []

    def _visible_page_text(self, driver) -> str:
        bodies = self._safe_find_elements(driver, "body")
        visible = " ".join(str(getattr(body, "text", "") or "") for body in bodies)
        if visible.strip():
            return visible.casefold()
        # Browser mocks and Chrome error pages do not always expose a body
        # element. This fallback is used only for explicit, conservative markers.
        try:
            return str(driver.page_source or "").casefold()
        except Exception:
            return ""

    def classify_maps_readiness(self, driver) -> MapsReadiness:
        """Classify rendered Maps evidence without equating missing cards to zero results."""
        current_url = str(getattr(driver, "current_url", "") or "")
        parsed = urlsplit(current_url)
        page_text = self._visible_page_text(driver)
        combined = f"{current_url.casefold()} {page_text}"

        if (
            parsed.scheme.casefold() == "chrome-error"
            or "site can't be reached" in page_text
            or "site cannot be reached" in page_text
            or classify_network_error(RuntimeError(combined)) is not None
        ):
            return MapsReadiness.NETWORK_DEGRADED

        host = (parsed.hostname or "").casefold()
        if "consent.google." in host or any(marker in page_text for marker in (
            "before you continue to google", "we use cookies and data",
            "accept all cookies", "reject all cookies",
        )):
            return MapsReadiness.CONSENT_REQUIRED

        if parsed.path.casefold().startswith("/sorry") or any(
            marker in page_text for marker in (
                "our systems have detected unusual traffic",
                "unusual traffic from your computer network",
                "verify you're not a robot", "verify you are not a robot",
                "complete the captcha", "recaptcha",
                "automated queries", "verify it's you",
                "sign in to continue to google maps",
            )
        ):
            return MapsReadiness.VERIFICATION_REQUIRED

        if any(marker in page_text for marker in (
            "no results found", "no results for", "google maps can't find",
            "google maps cannot find", "couldn't find any results",
            "could not find any results",
        )):
            return MapsReadiness.NO_RESULTS_CONFIRMED

        if self.is_individual_place_url(current_url):
            return MapsReadiness.READY_RESULTS

        anchors = self._safe_find_elements(driver, self._result_anchor_selector)
        if any(self.is_individual_place_url(self._result_url(anchor)) for anchor in anchors):
            return MapsReadiness.READY_RESULTS
        if self._safe_find_elements(driver, "div[role='feed']"):
            return MapsReadiness.READY_RESULTS
        return MapsReadiness.SEARCH_PAGE_NOT_READY

    def _prompt_for_manual_maps_action(self, query: str, *, consent: bool) -> bool:
        if self._headless:
            label = "consent" if consent else "verification"
            print(f"[!] Google Maps {label} requires --show-browser.")
            return False
        if consent:
            print("[!] Google Maps consent action required.")
            print("[!] Complete the consent/interstitial in the Chrome window.")
        else:
            self._collection_counters["maps_verification_prompts"] += 1
            print("[!] Google Maps verification required.")
            print("[!] Solve it manually in the Chrome window.")
        print("[!] When Maps results are visible, return here and press ENTER.")
        print("[!] Type q then ENTER to abort safely.")
        while True:
            try:
                choice = self._input_function(
                    f"Press ENTER to resume {query!r}, or q to quit: "
                ).strip().casefold()
            except (EOFError, KeyboardInterrupt):
                return False
            if choice == "q":
                return False
            if not choice:
                return True
            print("[!] Type q to quit, or press ENTER after completing the action.")

    def _reload_after_network_failure(self, driver) -> None:
        driver.refresh()
        if self.classify_maps_readiness(driver) == MapsReadiness.NETWORK_DEGRADED:
            raise ConnectionError("ERR_INTERNET_DISCONNECTED: Maps remains unavailable")

    def wait_for_maps_readiness(self, driver, query: str) -> MapsReadiness:
        """Wait through bounded not-ready states, resuming only the current query."""
        retry_index = 0
        while not self._stop_event.is_set():
            state = self.classify_maps_readiness(driver)
            if state in {MapsReadiness.READY_RESULTS, MapsReadiness.NO_RESULTS_CONFIRMED}:
                return state
            if state == MapsReadiness.VERIFICATION_REQUIRED:
                if not self._prompt_for_manual_maps_action(query, consent=False):
                    self._stop_event.set()
                    raise MapsManualAbort(MapsQueryState.VERIFICATION_ABORTED)
                continue
            if state == MapsReadiness.CONSENT_REQUIRED:
                if not self._prompt_for_manual_maps_action(query, consent=True):
                    self._stop_event.set()
                    raise MapsManualAbort(MapsQueryState.CONSENT_ABORTED)
                continue
            if state == MapsReadiness.NETWORK_DEGRADED:
                try:
                    self._network_relay.protect(
                        lambda: self._reload_after_network_failure(driver),
                        context=f"Google Maps query {query}",
                    )
                except (NetworkPauseExceeded, TargetSiteNetworkError) as error:
                    raise MapsManualAbort(MapsQueryState.NETWORK_INTERRUPTED) from error
                except Exception as error:
                    if classify_network_error(error):
                        raise MapsManualAbort(MapsQueryState.NETWORK_INTERRUPTED) from error
                    raise
                continue

            self._collection_counters["maps_search_not_ready"] += 1
            if retry_index >= len(self._readiness_delays):
                current_url = str(getattr(driver, "current_url", "") or "")
                if self.is_search_page_url(current_url):
                    self._collection_counters["search_page_urls_rejected"] += 1
                return MapsReadiness.TIMEOUT
            delay = self._readiness_delays[retry_index]
            retry_index += 1
            self._collection_counters["maps_readiness_retries"] += 1
            self._sleep_function(delay)
        return MapsReadiness.TIMEOUT

    def _collect_place_urls(self, anchors, seen_urls: set[str]) -> list[str]:
        accepted = []
        for anchor in anchors:
            url = self._result_url(anchor)
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            self._collection_counters["search_results_found"] += 1
            self._collection_counters["place_urls_extracted"] += 1
            if self.is_search_page_url(url):
                self._collection_counters["search_page_urls_rejected"] += 1
                continue
            if not self.is_individual_place_url(url):
                continue
            self._collection_counters["individual_place_urls_accepted"] += 1
            accepted.append(url)
        return accepted

    def get_cover_image(self, driver: WebDriver) -> str:
        """
        Get the cover image source URL from a search result.
            :param driver: The WebDriver instance.
            :return: The cover image source URL.
        """
        try:
            # Wait for the place panel to settle: Maps often renders an empty <h1>
            # first, so wait for non-empty title text. This also makes the panel
            # ready for every extractor that follows.
            self._wait.until(lambda drv: (drv.find_element(By.CSS_SELECTOR, "h1").text or "").strip())
            images = driver.find_elements(By.CSS_SELECTOR, "button[aria-label^='Photo'] img")
            if not images:
                images = [img for img in driver.find_elements(By.CSS_SELECTOR, "img")
                          if "googleusercontent" in (img.get_attribute("src") or "")]
            cover_image_src = (images[0].get_attribute("src") if images else "") or self._unavailable_text
        except Exception as e:
            _ = e
            cover_image_src = self._unavailable_text
        return cover_image_src

    def get_title(self, driver: WebDriver) -> str:
        """
        Get the title of a search result card.
            :param driver: The WebDriver instance.
            :return: The title text or the unavailable text.
        """

        try:
            # Wait for non-empty title text (the panel can render an empty <h1> first).
            title_text = self._wait.until(
                lambda drv: (drv.find_element(By.CSS_SELECTOR, "h1").text or "").strip()) or self._unavailable_text
        except Exception as e:
            _ = e
            title_text = self._unavailable_text
        return title_text

    def get_rating_in_card(self, driver: WebDriver) -> str:
        """
        Get the rating of a search result card.
            :param driver: The WebDriver instance.
            :return: The rating text or the unavailable text.
        """

        try:
            rating = driver.find_element(By.CSS_SELECTOR, "div.F7nice span[aria-hidden='true']")
            rating_text = rating.text or self._unavailable_text
        except Exception as e:
            _ = e
            rating_text = self._unavailable_text
        return rating_text

    def get_privacy_price(self, driver: WebDriver) -> str:
        """
        Get the privacy of a search result card.
            :param driver: The WebDriver instance.
            :return: The privacy text or the unavailable text.
        """

        try:
            price_privacy_text = self._unavailable_text
            for element in driver.find_elements(By.CSS_SELECTOR, "span[aria-label]"):
                aria = element.get_attribute("aria-label") or ""
                if aria.startswith("Price"):
                    price_privacy_text = (element.text.strip()
                                          or aria.replace("Price:", "").strip()
                                          or self._unavailable_text)
                    break
        except Exception as e:
            _ = e
            price_privacy_text = self._unavailable_text
        return price_privacy_text

    def get_category(self, driver: WebDriver) -> str:
        """
        Get the category of a search result card.
            :param driver: The WebDriver instance.
            :return: The category text or the unavailable text.
        """

        try:
            category_text = driver.find_element(By.CSS_SELECTOR, "button.DkEaL").text or self._unavailable_text
        except Exception as e:
            _ = e
            category_text = self._unavailable_text
        return category_text

    def get_address(self, driver: WebDriver) -> str:
        """
        Get the address of a search result card.
            :param driver: The WebDriver instance.
            :return: The address text or the unavailable text.
        """

        try:
            address = driver.find_element(By.CSS_SELECTOR, "button[data-item-id='address']")
            value = address.find_elements(By.CSS_SELECTOR, ".Io6YTe")
            if value and value[0].text.strip():
                address_text = value[0].text.strip()
            else:
                address_text = (address.get_attribute("aria-label") or "").replace("Address:", "").strip() \
                               or self._unavailable_text
        except Exception as e:
            _ = e
            address_text = self._unavailable_text
        return address_text

    def get_working_hours(self, driver: WebDriver) -> str:
        """
        Get the hours of a search result card.
            :param driver: The WebDriver instance.
            :return: The hours text or the unavailable text.
        """

        try:
            # Expand the weekly view when the toggle is present (reliable in
            # windowed mode; headless typically exposes only the current day).
            toggles = driver.find_elements(
                By.CSS_SELECTOR, "[aria-label='Show open hours for the week'], [data-item-id='oh']")
            if toggles:
                try:
                    toggles[0].click()
                except Exception:
                    try:
                        driver.execute_script("arguments[0].click();", toggles[0])
                    except Exception:
                        pass
                sleep(uniform(0.4, 0.8))

            day_order = {day: i for i, day in enumerate(
                ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])}
            rows = {}
            for element in driver.find_elements(By.CSS_SELECTOR, "[aria-label]"):
                aria = (element.get_attribute("aria-label") or "").strip()
                match = re.match(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),", aria)
                if match:
                    clean = re.sub(r",?\s*(Copy open hours|Hide open hours|Suggest.*)$", "", aria).strip()
                    rows.setdefault(match.group(1), clean)

            if rows:
                working_hours_text = ",".join(rows[day] for day in sorted(rows, key=lambda d: day_order[d]))
            else:
                # Fallback to the current-day hours block.
                working_hours_text = self._unavailable_text
                for selector in ("div.t39EBf", "div.OqCZI"):
                    block = driver.find_elements(By.CSS_SELECTOR, selector)
                    if block and block[0].text.strip():
                        working_hours_text = re.sub(r"\s*Suggest new hours\s*$", "",
                                                    block[0].text.replace("\n", " ").strip())
                        break
        except Exception as e:
            _ = e
            working_hours_text = self._unavailable_text
        return working_hours_text

    def get_menu_link(self, driver: WebDriver) -> str:
        """
        Get the menu_link of a search result card.
            :param driver: The WebDriver instance.
            :return: The menu_link text or the unavailable text.
        """

        try:
            menu_link = driver.find_element(By.CSS_SELECTOR, "a[data-item-id='menu']")
            menu_link_href = menu_link.get_attribute("href") or self._unavailable_text

        except Exception as e:
            _ = e
            menu_link_href = self._unavailable_text
        return menu_link_href

    def get_website_link(self, driver: WebDriver) -> str:
        """
        Get the web_link of a search result card.
            :param driver: The WebDriver instance.
            :return: The web_link text or the unavailable text.
        """

        try:
            website = driver.find_element(By.CSS_SELECTOR, "a[data-item-id='authority']")
            website_href = website.get_attribute("href") or self._unavailable_text

        except Exception as e:
            _ = e
            website_href = self._unavailable_text
        return website_href

    def get_phone_number(self, driver: WebDriver) -> str:
        """
        Get the phone number of a search result card.
            :param driver: The WebDriver instance.
            :return: The phone number text or the unavailable text.
        """

        try:
            phone = driver.find_element(By.CSS_SELECTOR, "button[data-item-id^='phone']")
            value = phone.find_elements(By.CSS_SELECTOR, ".Io6YTe")
            if value and value[0].text.strip():
                phone_href = value[0].text.strip()
            else:
                # data-item-id is "phone:tel:+49..." — fall back to that number.
                data_item_id = phone.get_attribute("data-item-id") or ""
                phone_href = data_item_id.split("tel:")[-1] if "tel:" in data_item_id else self._unavailable_text
        except Exception as e:
            _ = e
            phone_href = self._unavailable_text
        return phone_href

    def get_related_images_list(self, driver: WebDriver) -> str:
        """
        Get the images of a search result card.
            :param driver: The WebDriver instance.
            :return: The images text or the unavailable text.
        """

        try:
            related_images_src = []
            for image in driver.find_elements(By.CSS_SELECTOR, "img"):
                src = image.get_attribute("src") or ""
                if ("googleusercontent" in src or "streetviewpixels" in src) and src not in related_images_src:
                    related_images_src.append(src)
            related_images_data = ",".join(related_images_src) if related_images_src else self._unavailable_text

        except Exception as e:
            _ = e
            related_images_data = self._unavailable_text
        return related_images_data

    def get_about_description(self, driver: WebDriver) -> dict:
        """
        Get the description of a search result card.
            :param driver: The WebDriver instance.
            :return: The description text or the unavailable text dict.
        """

        about_dict = {"about_desc": self._unavailable_text}
        try:
            # "About" is now a tab in the place panel. Click it, then read the
            # "About <name>" region (amenities / description).
            for tab in driver.find_elements(By.CSS_SELECTOR, "button[role='tab']"):
                if (tab.get_attribute("aria-label") or "").startswith("About"):
                    try:
                        tab.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", tab)
                    break
            sleep(uniform(0.4, 0.8))

            regions = [region for region in driver.find_elements(By.CSS_SELECTOR, "div[aria-label^='About']")
                       if region.text.strip()]
            if regions:
                about_dict["about_desc"] = regions[0].text.strip().replace("\n", ",")
        except Exception as e:
            _ = e
            about_dict = {"about_desc": self._unavailable_text}
        return about_dict

    def reset_driver_for_next_run(self, result: any, driver: WebDriver) -> None:
        """
        Reset the driver to its main window after processing a search result.
            :param result: The search result link element.
            :param driver: The WebDriver instance.
        """
        if result != "continue":
            driver.close()
            self._maps_tabs_closed += 1
            driver.switch_to.window(self._main_handler)
            self._wait.until(lambda current: self._result_anchors(current))

    def scroll_to_the_end_event(self, driver: WebDriver) -> list:
        """
        Scroll to the end of search results and collect them.
            :param driver: The WebDriver instance.
            :return: A list of collected search result elements.
        """

        try:
            self._wait.until(
                lambda current: self._result_anchors(current)
                or self._safe_find_elements(current, "div[role='feed']")
                or self.is_individual_place_url(current.current_url)
            )
        except TimeoutException:
            current_url = str(getattr(driver, "current_url", "") or "")
            if self.is_individual_place_url(current_url):
                self._collection_counters["search_results_found"] += 1
                self._collection_counters["place_urls_extracted"] += 1
                self._collection_counters["individual_place_urls_accepted"] += 1
                return ["continue"]
            if self.is_search_page_url(current_url):
                self._collection_counters["search_page_urls_rejected"] += 1
            return []

        start_time = time()
        scroll_wait = 1
        last_count = 0
        stagnant_rounds = 0
        seen_urls = set()
        results = []
        while True:
            anchors = self._result_anchors(driver)
            results.extend(self._collect_place_urls(anchors, seen_urls))
            if self._inspection_limit and len(results) >= self._inspection_limit:
                results = results[:self._inspection_limit]
                break

            # The feed can transiently return no cards while re-rendering.
            if not anchors:
                stagnant_rounds += 1
                if stagnant_rounds >= 5:
                    break
                sleep(uniform(0.2, 0.6))
                continue

            driver.execute_script('arguments[0].scrollIntoView(true);', anchors[-1])
            driver.implicitly_wait(scroll_wait)

            feeds = driver.find_elements(By.CSS_SELECTOR, "div[role='feed']")
            if feeds:
                driver.execute_script(
                    "arguments[0].scrollTop = arguments[0].scrollHeight;", feeds[0]
                )

            # Prefer the semantic feed text; retain the legacy marker as a
            # compatibility fallback for older Maps layouts.
            feed_text = " ".join(
                str(getattr(feed, "text", "") or "").casefold() for feed in feeds
            )
            if "reached the end" in feed_text or "end of the list" in feed_text:
                break
            end_marker = driver.find_elements(By.CSS_SELECTOR, "span.HlvSq")
            if end_marker and "reached the end" in (end_marker[-1].text or "").lower():
                break

            # Layout-independent stop: the feed stopped producing new results.
            if len(seen_urls) == last_count:
                stagnant_rounds += 1
                if stagnant_rounds >= 5:
                    break
            else:
                stagnant_rounds = 0
                last_count = len(seen_urls)

            sleep(uniform(0.2, 0.6))
            elapsed_time = time() - start_time
            if elapsed_time > (int(self._scroll_minutes) * 60):  # 60 seconds = 1 minutes
                break

        return results

    def __pprint_override(self, query: str, status: str, results_indices: any([str, list[int]]) = "Calculating"):
        if self._verbose:
            self._print.print_with_lock(
                query=query, status=status, mode=self.__mode, results_indices=results_indices
            )
        else:
            self._print.print_with_lock(
                query=query, status=f"[Verbose is off] {status}",
                mode=self.__mode, results_indices=results_indices
            )

    def _scrape_result_and_store(self, driver: WebDriver, result: any, query: str,
                                 results_indices: list[int]):
        """
        Scrape and store data from a search result.
            :param driver: The WebDriver instance.
            :param result: The search result link element.
            :param query: The search query.
            :param results_indices: A list containing the current and total indices of results being processed.
        """

        temp_data = {}

        # latitude and longitude
        self.__pprint_override(query=query, status="Getting Latitude and longitude", results_indices=results_indices)
        lat, long, map_link = self.validate_result_link(result, driver)

        # get title
        self.__pprint_override(query=query, status="Getting title", results_indices=results_indices)
        card_title = self.get_title(driver)

        # Read the remaining cheap, strong identifiers before any website or
        # about/contact enrichment. Known companies return immediately.
        self.__pprint_override(query=query, status="Getting WebLink", results_indices=results_indices)
        card_website_link = self.get_website_link(driver)
        self.__pprint_override(query=query, status="Getting Phone Number", results_indices=results_indices)
        card_phone_number = self.get_phone_number(driver)
        identity = {
            "title": card_title,
            "map_link": map_link,
            "webpage": card_website_link,
            "phone_number": card_phone_number,
        }
        identity_values = identities_for(identity)
        title_available = str(card_title or "").strip().casefold() not in {
            "", "n/a", "none", "not available", "null", "unknown",
        }
        if not title_available and not any(identity_values.values()):
            # A timed-out result feed can leave the browser on /maps/search/.
            # That page is not a company and must never become an export row.
            self.reset_driver_for_next_run(result, driver)
            return "noise"
        if self._incremental and not self._authoritative:
            duplicate_kind = self._known_companies.duplicate_kind(identity)
            if duplicate_kind:
                self._observe_shadow(identity, duplicate_kind, query)
                self.reset_driver_for_next_run(result, driver)
                return duplicate_kind
            budget_reservation = self._acceptance_budget.try_reserve()
            if budget_reservation is None:
                self.reset_driver_for_next_run(result, driver)
                return "limit"
            # Reserve atomically so another query/thread skips the same company.
            if not self._known_companies.check_and_add(identity):
                budget_reservation.release()
                self._observe_shadow(identity, "same_run", query)
                self.reset_driver_for_next_run(result, driver)
                return "same_run"
            self._pending_identity = identity
            self._pending_budget_reservation = budget_reservation
            self._observe_shadow(identity, "", query)
        elif not self._authoritative:
            budget_reservation = self._acceptance_budget.try_reserve()
            if budget_reservation is None:
                self.reset_driver_for_next_run(result, driver)
                return "limit"
            self._pending_budget_reservation = budget_reservation
            self._observe_shadow(identity, "", query)

        # get cover image
        self.__pprint_override(query=query, status="Getting cover image", results_indices=results_indices)
        cover_image = self.get_cover_image(driver)

        # get rating
        self.__pprint_override(query=query, status="Getting rating", results_indices=results_indices)
        card_rating = self.get_rating_in_card(driver)

        # Get privacy price
        self.__pprint_override(query=query, status="Getting privacy price", results_indices=results_indices)
        privacy_price = self.get_privacy_price(driver)

        # get category
        self.__pprint_override(query=query, status="Getting Category", results_indices=results_indices)
        card_category = self.get_category(driver)

        # get address
        self.__pprint_override(query=query, status="Getting Address", results_indices=results_indices)
        card_address = self.get_address(driver)
        # Query intent and observed Maps evidence are deliberately separate.
        # The query may be compared with evidence, but can never fill observed
        # city/country fields.
        geography = resolve_maps_geography(
            card_address,
            query,
            query_spec=self._current_query_spec,
        )

        # get working hours
        self.__pprint_override(query=query, status="Getting Working hours", results_indices=results_indices)
        card_hours = self.get_working_hours(driver)

        # get menu link
        self.__pprint_override(query=query, status="Getting Menu Links", results_indices=results_indices)
        card_menu_link = self.get_menu_link(driver)

        website_data = {"website_enrichment_status": "NOT_ATTEMPTED"}
        if self._visit_company_websites:
            # Explicit opt-in only. PatternScrapper bounds navigation to the
            # Maps-provided homepage and normalized configured subpaths.
            self.__pprint_override(
                query=query, status="Getting WebLink Data",
                results_indices=results_indices,
            )
            website_data = self._web_pattern_scraper.find_patterns(
                driver, card_website_link, self._suggested_ext,
                self._unavailable_text,
            )
            website_data["website_enrichment_status"] = "ATTEMPTED"

        # get card images
        self.__pprint_override(query=query, status="Getting Images links", results_indices=results_indices)
        card_related_images = self.get_related_images_list(driver)

        # get card about
        self.__pprint_override(query=query, status="Getting About data", results_indices=results_indices)
        card_about = self.get_about_description(driver)

        # Reset driver again
        self.__pprint_override(query=query, status="Resetting Driver", results_indices=results_indices)
        self.reset_driver_for_next_run(result, driver)

        # Store scrapped data
        self.__pprint_override(query=query, status="Storing Data in List", results_indices=results_indices)

        temp_data["title"] = card_title
        temp_data["map_link"] = map_link
        temp_data["cover_image"] = cover_image
        temp_data["rating"] = card_rating
        temp_data["privacy_price"] = privacy_price
        temp_data["category"] = card_category
        temp_data["address"] = card_address
        temp_data["source_query"] = query
        temp_data.update(geography)
        temp_data["working_hours"] = card_hours
        temp_data["menu_link"] = card_menu_link
        temp_data["webpage"] = card_website_link
        temp_data["phone_number"] = card_phone_number
        temp_data["related_images"] = card_related_images
        temp_data["latitude"] = lat
        temp_data["longitude"] = long

        # pattern evaluation of website
        temp_data.update(website_data)

        # store about related data
        temp_data.update(card_about)

        # Store data in runtime. SQLite is the sole durable acceptance point in
        # authoritative mode; legacy mode keeps its CSV-first behavior.
        temp_data["added_at"] = discovery_timestamp()
        if self._authoritative:
            authoritative = self._authoritative_session.resolve(
                maps_observation(
                    temp_data, query=query, observed_at=temp_data["added_at"],
                ),
                self._acceptance_budget,
                query_index=self._current_query_index,
            )
            if authoritative.outcome == "new":
                self._collection_counters["companies_persisted"] += 1
            return authoritative.outcome

        temp_list = [temp_data]
        self.__pprint_override(query=query, status="Dumping data in CSV file", results_indices=results_indices)
        try:
            self._file_creator.create(list_of_dict_data=temp_list)
        except BaseException:
            if self._incremental and self._pending_identity:
                self._known_companies.discard(self._pending_identity)
            self._pending_identity = None
            if self._pending_budget_reservation is not None:
                self._pending_budget_reservation.release()
                self._pending_budget_reservation = None
            raise
        self._pending_budget_reservation.commit()
        self._pending_budget_reservation = None
        self._pending_identity = None
        self._collection_counters["companies_persisted"] += 1
        if self._record_sink is not None:
            self._record_sink(dict(temp_data))
        return "new"

    def _finish_query(self, query: str, state: MapsQueryState, stats: dict) -> str:
        """Record exactly one terminal state for a query and print its outcome."""
        successful = state in {MapsQueryState.COMPLETED, MapsQueryState.NO_RESULTS}
        counter = "maps_queries_completed" if successful else "maps_queries_blocked"
        self._collection_counters[counter] += 1
        self._query_states.append({"query": query, "state": state.value})
        if self._incremental or self._authoritative:
            print(f"Query: {query}")
            print(f"Query state: {state.value}")
            print(f"Inspected results: {stats['inspected']}")
            print(f"Already known skipped: {stats['known']}")
            print(f"Same-run duplicates skipped: {stats['same_run']}")
            print(f"New companies added: {stats['new']}")
            if self._authoritative:
                print(f"Updated companies: {stats['updated']}")
                print(f"New branches: {stats['branch']}")
                print(f"Review-only ambiguous: {stats['ambiguous']}")
                print(f"Review-only quarantined: {stats['quarantined']}")
            if self._summary is not None:
                with self._summary_lock:
                    self._summary["queries"] += 1
                    for key, value in stats.items():
                        self._summary[key] = self._summary.get(key, 0) + value
        self.__pprint_override(query=query, status=f"Query {state.value}")
        return state.value

    def start_scrapper(self, query: str) -> str:
        """
        Start the scraping process for a given query.
            :param query: The search query.
        """

        stats = {
            "inspected": 0, "known": 0, "same_run": 0, "new": 0,
            "updated": 0, "branch": 0, "ambiguous": 0, "quarantined": 0,
        }
        terminal_state = MapsQueryState.FAILED
        try:
            if self._verbose:
                self.__pprint_override(query=query, status="Initializing Browser")
            else:
                self.__pprint_override(query=query, status="Running the script")

            driver = self.get_or_create_driver()
            self.__pprint_override(query=query, status="Loading URL")

            if query.lower().strip().startswith("http"):
                self._network_relay.protect(
                    lambda: self.load_url(driver, query),
                    context=f"Google Maps query {query}",
                )
            else:
                self._network_relay.protect(
                    lambda: self.load_url(driver, self._maps_url),
                    context=f"Google Maps query {query}",
                )

            self.__pprint_override(query=query, status="Searching query")

            if not query.lower().strip().startswith("http"):
                self._network_relay.protect(
                    lambda: self.search_query(query),
                    context=f"Google Maps query {query}",
                )
            self._main_handler = driver.current_window_handle

            self.__pprint_override(query=query, status="Loading Links from GMAPS")

            readiness = self.wait_for_maps_readiness(driver, query)
            if readiness == MapsReadiness.NO_RESULTS_CONFIRMED:
                self._collection_counters["maps_no_results_confirmed"] += 1
                terminal_state = MapsQueryState.NO_RESULTS
                return self._finish_query(query, terminal_state, stats)
            if readiness == MapsReadiness.TIMEOUT:
                terminal_state = MapsQueryState.SEARCH_TIMEOUT
                return self._finish_query(query, terminal_state, stats)

            # load all the results
            results = self.scroll_to_the_end_event(driver)
            if self._authoritative:
                discovered_identities = []
                for discovered in results:
                    if discovered == "continue":
                        continue
                    try:
                        identity = self._result_url(discovered)
                    except Exception:
                        # Preserve the existing per-result stale-element
                        # handling; an anonymous item cannot be durably keyed.
                        continue
                    if identity:
                        discovered_identities.append(identity)
                self._authoritative_session.record_discovered_results(
                    self._current_query_index, discovered_identities,
                )

            result_indices = [len(results), 1]
            for result in results:
                if self._stop_event.is_set():
                    break
                if self._acceptance_budget.committed_exhausted():
                    break
                try:
                    result_identity = ""
                    if result != "continue":
                        href = self._result_url(result)
                        result_identity = href
                        if not self.is_individual_place_url(href):
                            if self._authoritative and result_identity:
                                self._authoritative_session.record_result_outcome(
                                    self._current_query_index,
                                    result_identity,
                                    outcome="REJECTED",
                                    rejection_reason="non_place_result_url",
                                )
                            if self.is_search_page_url(href):
                                self._collection_counters[
                                    "search_page_urls_rejected"
                                ] += 1
                            continue
                    if self._incremental and not self._authoritative and result != "continue":
                        duplicate_kind = self._known_companies.duplicate_kind({"map_link": href})
                        if duplicate_kind:
                            self._observe_shadow(
                                {"map_link": href}, duplicate_kind, query,
                            )
                            stats["inspected"] += 1
                            stats[duplicate_kind] += 1
                            continue
                    stats["inspected"] += 1
                    if self._authoritative and result_identity:
                        self._authoritative_session.record_result_outcome(
                            self._current_query_index,
                            result_identity,
                            inspected=True,
                        )
                    # Scrape and store data
                    outcome = self._scrape_result_and_store(
                        driver=driver, result=result, query=query,
                        results_indices=result_indices,
                    )
                    if (self._incremental or self._authoritative) and outcome in stats:
                        stats[outcome] += 1
                    if self._authoritative and result_identity:
                        self._authoritative_session.record_result_outcome(
                            self._current_query_index,
                            result_identity,
                            inspected=True,
                            outcome=outcome,
                        )
                    if outcome == "query_limit":
                        break
                except RegistryUnavailableError:
                    self._stop_event.set()
                    raise
                except Exception as e:
                    if self._authoritative and result_identity:
                        self._authoritative_session.record_result_outcome(
                            self._current_query_index,
                            result_identity,
                            inspected=True,
                            outcome="REJECTED",
                            rejection_reason=f"inspection_error:{type(e).__name__}",
                        )
                    # One bad result (stale element, timeout, IO error) must not abort
                    # the whole query — log it, recover the window state, and continue.
                    self.__pprint_override(query=query, status=f"Skipping result ({type(e).__name__})",
                                           results_indices=result_indices)
                    if self._incremental and self._pending_identity:
                        self._known_companies.discard(self._pending_identity)
                        self._pending_identity = None
                    if self._pending_budget_reservation is not None:
                        self._pending_budget_reservation.release()
                        self._pending_budget_reservation = None
                    try:
                        for handle in list(driver.window_handles):
                            if handle != self._main_handler:
                                driver.switch_to.window(handle)
                                driver.close()
                        driver.switch_to.window(self._main_handler)
                    except Exception:
                        pass
                finally:
                    self.close_extra_tabs(driver)
                    result_indices[1] += 1

            terminal_state = MapsQueryState.COMPLETED
        except MapsManualAbort as error:
            terminal_state = error.terminal_state
        except RegistryUnavailableError:
            self._stop_event.set()
            raise
        except NoSuchWindowException:
            self.__pprint_override(query=query, status="Browser Closed")
            self.quit_driver()
            terminal_state = MapsQueryState.FAILED
        except (NetworkPauseExceeded, TargetSiteNetworkError) as error:
            self.__pprint_override(
                query=query, status=f"Network interrupted ({type(error).__name__})"
            )
            terminal_state = MapsQueryState.NETWORK_INTERRUPTED
        except Exception as e:
            # Distinguish a genuine mid-run failure from a user-closed browser.
            self.__pprint_override(query=query, status=f"Aborted ({type(e).__name__}: {e})")
            terminal_state = (
                MapsQueryState.NETWORK_INTERRUPTED
                if classify_network_error(e) else MapsQueryState.FAILED
            )
        return self._finish_query(query, terminal_state, stats)

if __name__ == '__main__':
    App = GoogleMaps()
    App.start_scrapper("Girl & The Goat")
    # App.start_scrapper("restaurants near me")
