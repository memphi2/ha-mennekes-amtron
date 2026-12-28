"""One file selection for working-tree builds and immutable release checks."""

from collections.abc import Mapping

from release_version import DEFAULT_REPOSITORY

DOMAIN = "mennekes_amtron_rtu"
PREFIX = f"custom_components/{DOMAIN}/"
HACS_ZIP_NAME = DEFAULT_REPOSITORY.rsplit("/", 1)[1] + ".zip"
PACKAGE_METADATA = ("LICENSE", "NOTICE")
ENGLISH = "translations/en.json"

# Direct connections run the shared ModbusService, without the HTTP server.
SERVICE_ONLY = {
    "device/app_adapter_setup.py",
    "device/app_nav.py",
    "device/app_settings.py",
    "device/console_http.py",
    "device/privileges.py",
    "device/runtime_settings.py",
    "device/server.py",
    "device/service_http.py",
    "device/service_overview.py",
}


def integration_files[T](sources: Mapping[str, T]) -> dict[str, T]:
    """Select the integration and derive the English locale from strings.json."""
    files = {
        name: source for name, source in sources.items()
        if name != "quality_scale.yaml" and name not in SERVICE_ONLY
        and not (name.startswith("device/") and name.endswith((".html", ".js", ".css")))
    }
    if "strings.json" in files:
        files[ENGLISH] = files["strings.json"]
    return files
