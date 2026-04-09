"""Standalone installer for the scrapeme_browsers package.

Install from GitHub:
    pip install "scrapeme-browsers @ git+https://github.com/barbatus/scrapeme.git"
"""

from setuptools import setup

setup(
    name="scrapeme-browsers",
    version="0.1.0",
    description="Camoufox and CDP browser wrappers for web scraping",
    python_requires=">=3.12",
    packages=["scrapeme_browsers"],
    package_dir={"scrapeme_browsers": "backend/app/pipeline/scraper/browsers"},
    install_requires=[
        "playwright",
        "psutil",
        "browserforge>=1.2.4",
        "camoufox[geoip] @ git+https://github.com/barbatus/camoufox.git@main#subdirectory=pythonlib",
        "hrequests[all] @ git+https://github.com/barbatus/hrequests.git@main",
    ],
)
