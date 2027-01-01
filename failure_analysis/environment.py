"""The site, the network, the browser or the settings stopped the test."""
import re

from .models import FailureCategory as C, Verdict as V
from .rules import Rule, RuleAnalyzer, runtime_value

_NET = (r"net::ERR_(?:NAME_NOT_RESOLVED|NAME_RESOLUTION_FAILED|INTERNET_DISCONNECTED|ADDRESS_UNREACHABLE|"
        r"CONNECTION_[A-Z_]+|TIMED_OUT|EMPTY_RESPONSE|NETWORK_CHANGED|PROXY_[A-Z_]+|TUNNEL_[A-Z_]+|CERT_[A-Z_]+|"
        r"SSL_[A-Z_]+)\b")
_CY_REQUEST = re.compile(r"^(?:CypressError: )?`?cy\.(?:visit|request)\(\)`? failed")


class SiteDownAnalyzer(RuleAnalyzer):
    """The report's own "Site unavailable" label (qaSiteDown / siteDown). It comes
    from the page's text, which the app controls, so alone it never settles."""
    analyzer_id = "site_down"
    category = C.ENVIRONMENT
    DOWN = Rule("The page looked like the site was down while this test ran.",
                "Check that the site is up, then run the test again.", V.ENVIRONMENT, .7)
    SERVER_ERROR = Rule("The page showed a server error (HTTP 500).",
                        "Look at the server log for this request; it is often a bug in the app.",
                        V.APP_BUG, .6, category=C.BACKEND)

    def _rule(self, context):
        reason = runtime_value(context, "site_down")
        if not reason:
            return None
        return self.SERVER_ERROR if "500 " in reason or "server error page" in reason else self.DOWN


class NetworkAnalyzer(RuleAnalyzer):
    analyzer_id = "network"
    category = C.NETWORK
    rules = (
        Rule("The browser could not reach the address the test opened.",
             "Check the address, the connection, the VPN or proxy, then run again.", V.ENVIRONMENT, .95,
             first_line=re.compile(r"^(?:Error: )?(?:(?:page|frame)\.\w+: |unknown error: )" + _NET)),
        Rule("Cypress could not reach the address the test opened.",
             "Check the address, the connection, the VPN or proxy, then run again.", V.ENVIRONMENT, .95,
             first_line=_CY_REQUEST,
             anywhere=re.compile(r"^ *> Error: .*\b(?:ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ETIMEDOUT|ECONNRESET)\b", re.M)),
        Rule("The site did not answer, so Cypress ran no test.",
             "Check that the site is up and the address is right, then run again.", V.ENVIRONMENT, .95,
             first_line=re.compile(r"^Cypress could not verify that this server is running: ")),
        Rule("The server answered this request with an error (HTTP 5xx).",
             "Look at the server log for this request; it is often a bug in the app.", V.APP_BUG, .6,
             first_line=_CY_REQUEST, anywhere=re.compile(r"^ *> 5\d\d: ", re.M), category=C.BACKEND),
        Rule("The page did not finish opening in time.",
             "Open the address yourself: if it is slow or never loads, check the server.", V.ENVIRONMENT, .6,
             first_line=re.compile(r"^TimeoutError: page\.(?:goto|reload): Timeout \d+ms exceeded")),
        Rule("A request the test sent itself got no answer.",
             "Check that the API address is right and the service is up.", V.ENVIRONMENT, .6,
             first_line=re.compile(r"^TypeError: fetch failed$|^API request failed: ")),
    )


class BrowserAnalyzer(RuleAnalyzer):
    analyzer_id = "browser"
    category = C.ENVIRONMENT
    rules = (
        Rule("The browser could not be started.",
             "Install or update the browser and its driver, or check the grid settings.", V.ENVIRONMENT, .95,
             types=frozenset({"SessionNotCreatedException", "NoSuchDriverException"})),
        Rule("The browser could not be started.",
             "Install or update the browser and its driver, or check the grid settings.", V.ENVIRONMENT, .95,
             first_line=re.compile(r"^(?:Error: )?browserType\.(?:launch|connect)\w*: |^(?:Error: )?\[grid\] |"
                                   r"^[\w ]{1,40} isn't installed on this PC |^Couldn't download msedgedriver ")),
        Rule("The browser closed or stopped answering during the test.",
             "Run the test again; if it repeats, check the memory and the browser version.", V.ENVIRONMENT, .8,
             types=frozenset({"NoSuchSessionException", "UnreachableBrowserException"})),
        # Not settled: a test that closes its own page ends the same way.
        Rule("The page or the browser closed during the test.",
             "Run the test again; if it repeats, check whether the test closes the page itself.", V.ENVIRONMENT, .6,
             first_line=re.compile(r"^(?:Error: )?[\w.]+: Target page, context or browser has been closed")),
    )


class CredentialsAnalyzer(RuleAnalyzer):
    analyzer_id = "credentials"
    category = C.AUTHENTICATION
    rules = (
        Rule("A user name, password or code secret the test needs is not set.",
             "Fill in the missing setting named in the error, then run again.", V.ENVIRONMENT, 1.0,
             first_line=re.compile(r"^(?:Error: )?[A-Z][A-Z0-9_]{1,60} is not (?:set: add |a valid authenticator secret)")),
    )
