"""Standalone installer for the scrapeme scraper package.

Install from GitHub:
    pip install "scrapeme-scraper @ git+https://github.com/barbatus/scrapeme.git"
"""

from setuptools import setup

setup(
    name="scrapeme-scraper",
    version="0.1.0",
    description="Web scraper with Camoufox browser, bot detection, and challenge solving",
    license="MIT",
    python_requires=">=3.12",
    packages=[
        "scrapeme_scraper",
        "scrapeme_scraper.browsers",
        "scrapeme_scraper.solvers",
    ],
    package_dir={
        "scrapeme_scraper": "backend/app/pipeline/scraper",
        "scrapeme_scraper.browsers": "backend/app/pipeline/scraper/browsers",
        "scrapeme_scraper.solvers": "backend/app/pipeline/scraper/solvers",
    },
    package_data={
        "scrapeme_scraper": ["py.typed"],
    },
    install_requires=[
        "playwright",
        "psutil",
        "browserforge>=1.2.4",
        "camoufox[geoip] @ git+https://github.com/barbatus/camoufox.git@34491417e4fe386c6a0ea88337f158935177cd38#subdirectory=pythonlib",
        "hrequests[all] @ git+https://github.com/barbatus/hrequests.git@main",
        "markdownify",
        "capsolver",
        "2captcha-python",
    ],
)
