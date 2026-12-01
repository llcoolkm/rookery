"""Rookery: explicit local messaging for independently running agents."""
from importlib.metadata import PackageNotFoundError, version

try:
    PACKAGE_VERSION = version("rookery-agents")
except PackageNotFoundError:
    PACKAGE_VERSION = "dev"
