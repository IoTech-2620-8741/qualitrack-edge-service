"""Web layer of the Dashboard bounded context (ADR-0019).

Serves plain HTML pages under ``/dashboard/``: one page links the Edge with its
Edge Gateway, or signs in with the credentials it is linked with, and another
shows the status of the Edge and signs out. It is a plain ``flask.Blueprint``,
so it stays out of the OpenAPI document of the routes of the nodes. It answers
only on ``DASHBOARD_PORT``, which the HTTPS proxy of the station reaches.
"""

import hmac
from urllib.parse import urlsplit

from flask import Blueprint, Response, current_app, g, redirect, render_template, request, url_for

from dashboard.application.errors import (
    EdgeNotLinked,
    NodeAlreadyRegistered,
    NodeNotAssigned,
    SignInRejected,
    TooManyAttempts,
)
from dashboard.domain.entities import OperatorSession
from shared.infrastructure.cloud_session import CloudRejectedError, CloudUnavailableError

SESSION_COOKIE = "qualitrack_edge_session"

dashboard_web = Blueprint(
    "dashboard", __name__, url_prefix="/dashboard", template_folder="templates", static_folder="static"
)

_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    # same-origin, not no-referrer: under no-referrer browsers send Origin: null on the forms of the dashboard.
    "Referrer-Policy": "same-origin",
}


def _plain(message: str, status: int) -> Response:
    return Response(message, status, mimetype="text/plain")


def _access():
    return current_app.extensions["dashboard_access_service"]


def _administration():
    return current_app.extensions["dashboard_administration_service"]


@dashboard_web.before_request
def _serve_only_on_the_dashboard_port():
    # The nodes reach PORT over plain HTTP; the operators reach DASHBOARD_PORT through the HTTPS proxy.
    if request.environ.get("SERVER_PORT") != str(current_app.config["DASHBOARD_PORT"]):
        return _plain("The dashboard is served over HTTPS: open https://<station>/dashboard/", 404)


@dashboard_web.before_request
def _refuse_cross_site_posts():
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if not origin or urlsplit(origin).netloc != request.host:
            return _plain("Cross-site request refused.", 403)


@dashboard_web.before_request
def _load_operator_session():
    g.operator_session = _access().session(request.cookies.get(SESSION_COOKIE))


@dashboard_web.after_request
def _add_security_headers(response: Response) -> Response:
    response.headers.update(_SECURITY_HEADERS)
    return response


def _require_operator() -> OperatorSession | Response:
    """Return the session of the operator, or the response that refuses the request.

    Without a session it redirects to the sign-in page. A POST must also carry
    the CSRF token of the session in its ``csrf_token`` field.
    """
    session = g.operator_session
    if session is None:
        return redirect(url_for("dashboard.sign_in"), 303)
    if request.method == "POST" and not hmac.compare_digest(
        request.form.get("csrf_token", "").encode(), session.csrf_token.encode()
    ):
        return _plain("The form expired. Reload the page and try again.", 403)
    return session


def _sign_in_page(error: str | None = None, status: int = 200):
    administration = _administration()
    page = render_template(
        "dashboard/sign_in.html",
        linked=administration.current_link() is not None,
        rejected_at=administration.rejected_at,
        error=error,
    )
    return page, status


@dashboard_web.get("/")
def index():
    """Show the status of the Edge to a signed-in operator."""
    if not _administration().enabled:
        return render_template("dashboard/disabled.html")
    operator = _require_operator()
    if not isinstance(operator, OperatorSession):
        return operator
    return _status_page(operator)


def _status_page(operator: OperatorSession, error: str | None = None, status: int = 200):
    edge = _administration().status()
    if edge is None:  # the cloud dropped the link after the session was checked
        return redirect(url_for("dashboard.sign_in"), 303)
    page = render_template("dashboard/index.html", edge=edge, csrf_token=operator.csrf_token, error=error)
    return page, status


@dashboard_web.get("/sign-in")
def sign_in():
    """Show the form that links the Edge, or signs in once it is linked."""
    if not _administration().enabled or g.operator_session is not None:
        return redirect(url_for("dashboard.index"), 303)
    return _sign_in_page()


@dashboard_web.post("/sign-in")
def submit_sign_in():
    """Link the Edge with the credentials of its Gateway, or sign in with them."""
    if not _administration().enabled:
        return redirect(url_for("dashboard.index"), 303)
    device_id = request.form.get("device_id", "").strip()
    api_key = request.form.get("api_key", "").strip()
    try:
        operator = _access().sign_in(device_id, api_key)
    except TooManyAttempts:
        return _sign_in_page("Too many failed attempts. Wait a minute and try again.", 429)
    except SignInRejected:
        return _sign_in_page("Invalid DEVICE ID or API KEY.", 401)
    except CloudRejectedError as error:
        if error.status_code == 401:
            return _sign_in_page("The cloud refused this DEVICE ID and API KEY.", 401)
        return _sign_in_page(str(error), 403 if error.status_code == 403 else 502)
    except CloudUnavailableError:
        return _sign_in_page("The cloud cannot be reached. Nothing was saved; try again.", 503)
    except ValueError:
        return _sign_in_page("Enter the DEVICE ID and the API KEY of the Edge Gateway.", 400)
    response = redirect(url_for("dashboard.index"), 303)
    # No max_age: the server ends the session, the cookie only carries its token. Secure in production, where
    # Caddy serves HTTPS; in development only over HTTPS, since browsers drop a Secure cookie sent over plain HTTP.
    secure = current_app.config["APP_ENV"] == "production" or request.is_secure
    response.set_cookie(SESSION_COOKIE, operator.token, secure=secure, httponly=True, samesite="Strict",
                        path="/dashboard")
    return response


@dashboard_web.post("/sign-out")
def sign_out():
    """End the session of the operator."""
    operator = _require_operator()
    if not isinstance(operator, OperatorSession):
        return operator
    _access().sign_out(operator.token)
    response = redirect(url_for("dashboard.sign_in"), 303)
    response.delete_cookie(SESSION_COOKIE, path="/dashboard")
    return response


@dashboard_web.post("/nodes")
def register_node():
    """Register a node the cloud assigns to this Edge and show its API key once."""
    operator = _require_operator()
    if not isinstance(operator, OperatorSession):
        return operator
    device_id = request.form.get("device_id", "").strip()
    device_type = request.form.get("device_type", "").strip()
    try:
        api_key = _administration().register_node(device_id, device_type)
    except NodeNotAssigned:
        return _status_page(operator, "The cloud does not assign this node to this Edge Gateway, or it is not operational.", 403)
    except NodeAlreadyRegistered:
        return _status_page(operator, "This node is already registered in this Edge.", 409)
    return render_template("dashboard/api_key.html", device_id=device_id, api_key=api_key)


@dashboard_web.post("/unlink")
def unlink():
    """Unlink the Edge from its Gateway after the operator types its DEVICE ID."""
    operator = _require_operator()
    if not isinstance(operator, OperatorSession):
        return operator
    link = _administration().current_link()
    if link is not None:
        if request.form.get("confirm_device_id", "").strip() != link.device_id:
            return _status_page(operator, "Type the DEVICE ID of the Edge Gateway to unlink it.", 400)
        try:
            _access().unlink()
        except EdgeNotLinked:  # a double submit, or the cloud dropped the link a moment earlier
            pass
    response = redirect(url_for("dashboard.sign_in"), 303)
    response.delete_cookie(SESSION_COOKIE, path="/dashboard")
    return response


def init_routes(app) -> None:
    """Register the dashboard blueprint in the application.

    Args:
        app: The ``OpenAPI`` application that receives the routes.
    """
    app.register_blueprint(dashboard_web)
