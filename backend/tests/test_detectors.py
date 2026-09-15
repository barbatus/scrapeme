"""Content-level bot-wall detection: the phrases a soft block shows inside an otherwise normal page shell."""

from app.pipeline.scraper.solvers.detectors import CHECK_BOT_RE, MIN_CONTENT_LENGTH

PERIMETERX_SOFT_BLOCK = (
    "EPA to roll back Biden-era limits on power plant emissions (ICLN:NASDAQ) | Seeking Alpha\n\n"
    "Ooops...\nSomething went wrong while loading this page.Reload"
    "To ensure this doesn't happen in the future, please enable Javascript and cookies in your browser."
)
PERIMETERX_CHALLENGE = (
    "Access to this page has been denied\nTo continue, please prove you are not a robot\nPress & Hold"
)
# Yahoo Finance renders this in its page chrome on perfectly good article pages.
YAHOO_CHROME = (
    "Finance News: Wall Street, financial markets, stocks, securities and more from Yahoo Finance "
    "Oops, something went wrong [Skip to navigation](#navigation-container) [Skip to main content](#nimbus-app)"
)
REAL_NEWS_BRIEF = (
    "EPA to roll back Biden-era limits on power plant emissions (ICLN:NASDAQ) | Seeking Alpha\n\n"
    "The U.S. Environmental Protection Agency said it will repeal the limits on carbon emissions from "
    "power plants set under the previous administration, a move welcomed by utilities."
)


def test_soft_block_text_is_a_wall() -> None:
    assert CHECK_BOT_RE.search(PERIMETERX_SOFT_BLOCK[:MIN_CONTENT_LENGTH])


def test_challenge_page_text_is_a_wall() -> None:
    assert CHECK_BOT_RE.search(PERIMETERX_CHALLENGE[:MIN_CONTENT_LENGTH])


def test_short_real_article_is_not_a_wall() -> None:
    assert CHECK_BOT_RE.search(REAL_NEWS_BRIEF[:MIN_CONTENT_LENGTH]) is None


def test_site_chrome_error_text_is_not_a_wall() -> None:
    assert CHECK_BOT_RE.search(YAHOO_CHROME[:MIN_CONTENT_LENGTH]) is None
