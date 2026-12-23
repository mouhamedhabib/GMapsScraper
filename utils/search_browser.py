"""Search-owned Chrome configuration, readiness checks, and lifecycle."""

from __future__ import annotations

from dataclasses import dataclass, replace
import fcntl
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import Callable


DEFAULT_SEARCH_CHROME_BINARY = Path("/usr/bin/google-chrome")
DEFAULT_SEARCH_CHROMEDRIVER = Path(
    "/home/wsl/.cache/selenium/chromedriver/linux64/151.0.7922.138/chromedriver"
)
SEARCH_PROFILE_LOCK_NAME = ".search-browser.lock"


class SearchBrowserError(RuntimeError):
    """Base class for a typed Search browser interruption."""


class SearchBrowserReadinessError(SearchBrowserError):
    """The configured local Chrome stack is not ready for use."""


class SearchBrowserUnavailableError(SearchBrowserError):
    """A Search browser could not be created or replaced."""


class SearchBrowserCleanupError(SearchBrowserError):
    """A Search-owned browser did not shut down cleanly."""


@dataclass(frozen=True)
class SearchBrowserConfig:
    """Explicit local browser inputs for one independent Search run."""

    chrome_binary: Path = DEFAULT_SEARCH_CHROME_BINARY
    chromedriver: Path = DEFAULT_SEARCH_CHROMEDRIVER
    windowed: bool = False
    profile_directory: Path | None = None
    maximum_replacements: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "chrome_binary", Path(self.chrome_binary))
        object.__setattr__(self, "chromedriver", Path(self.chromedriver))
        if self.profile_directory is not None:
            object.__setattr__(
                self, "profile_directory", Path(self.profile_directory),
            )
        if self.maximum_replacements not in {0, 1}:
            raise ValueError("Search permits at most one browser replacement")
        if self.profile_directory is not None and not self.windowed:
            raise ValueError(
                "A persistent Search profile requires windowed manual verification"
            )


@dataclass(frozen=True)
class SearchBrowserReadiness:
    """Preflight evidence for an explicit, major-compatible local stack."""

    chrome_binary: Path
    chromedriver: Path
    chrome_version: str
    chromedriver_version: str
    chrome_major: int
    chromedriver_major: int


VersionReader = Callable[[Path], str]
DriverBuilder = Callable[[SearchBrowserConfig, SearchBrowserReadiness, Path], object]


def _read_executable_version(path: Path) -> str:
    """Read a local executable version without invoking Selenium Manager."""
    try:
        output = subprocess.check_output(
            [str(path), "--version"],
            stderr=subprocess.DEVNULL,
            timeout=5,
            text=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SearchBrowserReadinessError(
            f"Unable to read browser component version: {path}"
        ) from error
    return output.strip()


def _version_number(value: str, component: str) -> tuple[str, int]:
    match = re.search(r"\b(\d+(?:\.\d+){2,3})\b", str(value))
    if match is None:
        raise SearchBrowserReadinessError(
            f"Unable to parse {component} version"
        )
    version = match.group(1)
    return version, int(version.split(".", 1)[0])


def _resolve_executable(path: Path, component: str) -> Path:
    try:
        resolved = path.expanduser().resolve(strict=True)
    except OSError as error:
        raise SearchBrowserReadinessError(
            f"Configured {component} executable does not exist: {path}"
        ) from error
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise SearchBrowserReadinessError(
            f"Configured {component} path is not an executable file: {path}"
        )
    return resolved


def preflight_search_browser(
    config: SearchBrowserConfig,
    *,
    version_reader: VersionReader = _read_executable_version,
) -> SearchBrowserReadiness:
    """Fail closed unless explicit Chrome and driver files are compatible."""
    chrome_binary = _resolve_executable(config.chrome_binary, "Chrome")
    chromedriver = _resolve_executable(config.chromedriver, "ChromeDriver")
    chrome_version, chrome_major = _version_number(
        version_reader(chrome_binary), "Chrome",
    )
    driver_version, driver_major = _version_number(
        version_reader(chromedriver), "ChromeDriver",
    )
    if chrome_major != driver_major:
        raise SearchBrowserReadinessError(
            "Chrome and ChromeDriver major versions do not match: "
            f"{chrome_major} != {driver_major}"
        )
    return SearchBrowserReadiness(
        chrome_binary=chrome_binary,
        chromedriver=chromedriver,
        chrome_version=chrome_version,
        chromedriver_version=driver_version,
        chrome_major=chrome_major,
        chromedriver_major=driver_major,
    )


def build_search_chrome_driver(
    config: SearchBrowserConfig,
    readiness: SearchBrowserReadiness,
    profile_directory: Path,
):
    """Build standard Selenium Chrome from only the preflighted local paths."""
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    options = webdriver.ChromeOptions()
    options.binary_location = str(readiness.chrome_binary)
    if not config.windowed:
        options.add_argument("--headless=new")
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--window-size=1440,1200")
    options.add_argument(f"--user-data-dir={profile_directory}")
    service = Service(executable_path=str(readiness.chromedriver))
    return webdriver.Chrome(service=service, options=options)


class SearchBrowserSession:
    """Own one Search browser/profile and permit one explicit replacement."""

    def __init__(
        self,
        config: SearchBrowserConfig,
        *,
        driver_builder: DriverBuilder = build_search_chrome_driver,
        version_reader: VersionReader = _read_executable_version,
        readiness_required: bool = True,
        deadline_checker: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.driver_builder = driver_builder
        self.version_reader = version_reader
        self.readiness_required = readiness_required
        self.deadline_checker = deadline_checker
        self.readiness: SearchBrowserReadiness | None = None
        self.driver = None
        self.replacements = 0
        self._temporary_profile: TemporaryDirectory | None = None
        self._profile_directory: Path | None = None
        self._profile_lock = None

    @classmethod
    def for_injected_driver(
        cls,
        *,
        windowed: bool,
        driver_factory: Callable[..., object],
        deadline_checker: Callable[[], None] | None = None,
    ) -> "SearchBrowserSession":
        """Adapt an explicit offline provider without touching local binaries."""
        config = SearchBrowserConfig(windowed=windowed)

        def build(_config, _readiness, _profile):
            return driver_factory(windowed=windowed)

        return cls(
            config,
            driver_builder=build,
            readiness_required=False,
            deadline_checker=deadline_checker,
        )

    def _check_deadline(self) -> None:
        if self.deadline_checker is not None:
            self.deadline_checker()

    @property
    def profile_directory(self) -> Path | None:
        return self._profile_directory

    def _prepare_profile(self) -> Path:
        if self.config.profile_directory is None:
            self._temporary_profile = TemporaryDirectory(
                prefix="google-search-profile-",
            )
            self._profile_directory = Path(self._temporary_profile.name)
            return self._profile_directory

        try:
            profile = self.config.profile_directory.expanduser().resolve(strict=True)
        except OSError as error:
            raise SearchBrowserReadinessError(
                "Configured persistent Search profile does not exist"
            ) from error
        if not profile.is_dir():
            raise SearchBrowserReadinessError(
                f"Search profile is not a directory: {profile}"
            )
        if profile.stat().st_mode & 0o077:
            raise SearchBrowserReadinessError(
                "Persistent Search profile must not be accessible by group or others"
            )
        lock_path = profile / SEARCH_PROFILE_LOCK_NAME
        try:
            lock = lock_path.open("a+", encoding="utf-8")
        except OSError as error:
            raise SearchBrowserReadinessError(
                f"Persistent Search profile cannot be locked: {profile}"
            ) from error
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            lock.close()
            raise SearchBrowserReadinessError(
                f"Persistent Search profile is already in use: {profile}"
            ) from error
        self._profile_lock = lock
        self._profile_directory = profile
        return profile

    def _create(self):
        self._check_deadline()
        profile = self._profile_directory or self._prepare_profile()
        if self.readiness_required:
            if self.readiness is None:
                self.readiness = preflight_search_browser(
                    self.config, version_reader=self.version_reader,
                )
        else:
            self.readiness = SearchBrowserReadiness(
                self.config.chrome_binary,
                self.config.chromedriver,
                "injected",
                "injected",
                0,
                0,
            )
        try:
            driver = self.driver_builder(self.config, self.readiness, profile)
        except SearchBrowserError:
            raise
        except Exception as error:
            raise SearchBrowserUnavailableError(
                "Search Chrome driver is unavailable"
            ) from error
        try:
            self._check_deadline()
        except BaseException:
            try:
                driver.quit()
            except Exception:
                pass
            raise
        return driver

    def __enter__(self) -> "SearchBrowserSession":
        try:
            self.driver = self._create()
        except BaseException:
            self._release_profile()
            raise
        return self

    def replace(self):
        self._check_deadline()
        if self.replacements >= self.config.maximum_replacements:
            raise SearchBrowserUnavailableError(
                "Search browser replacement limit is exhausted"
            )
        self._quit_driver(suppress=False)
        self.replacements += 1
        self.driver = self._create()
        self._check_deadline()
        return self.driver

    def _quit_driver(self, *, suppress: bool) -> None:
        driver, self.driver = self.driver, None
        if driver is None:
            return
        try:
            driver.quit()
        except Exception as error:
            if not suppress:
                raise SearchBrowserCleanupError(
                    "Search Chrome driver cleanup failed"
                ) from error

    def _release_profile(self) -> None:
        if self._profile_lock is not None:
            try:
                fcntl.flock(self._profile_lock.fileno(), fcntl.LOCK_UN)
            finally:
                self._profile_lock.close()
                self._profile_lock = None
        if self._temporary_profile is not None:
            self._temporary_profile.cleanup()
            self._temporary_profile = None
        self._profile_directory = None

    def __exit__(self, error_type, _error, _traceback) -> bool:
        cleanup_error = None
        try:
            self._quit_driver(suppress=error_type is not None)
        except SearchBrowserCleanupError as error:
            cleanup_error = error
        finally:
            self._release_profile()
        if cleanup_error is not None:
            raise cleanup_error
        return False


def config_with_windowed(
    config: SearchBrowserConfig | None,
    *,
    windowed: bool,
) -> SearchBrowserConfig:
    """Return a config aligned with the exact IMP-01 window mode."""
    if config is None:
        return SearchBrowserConfig(windowed=windowed)
    if config.windowed != windowed:
        raise ValueError("Search browser config windowed mode does not match the run")
    return replace(config)
