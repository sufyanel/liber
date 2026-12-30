import logging
import time
import uuid

from psycopg2.errors import DeadlockDetected, LockNotAvailable, SerializationFailure

from odoo import _, http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

SCHEMA_VERSION = "3.0"
# Two requests changed the same thing at once.
RETRIED = (DeadlockDetected, LockNotAvailable, SerializationFailure)


class GlobalSearchController(http.Controller):
    """Versioned JSON-RPC boundary for Global Search."""

    def _success(self, data, started_at, request_id):
        return {
            "success": True,
            "schema_version": SCHEMA_VERSION,
            "request_id": request_id,
            "duration_ms": round((time.monotonic() - started_at) * 1000, 2),
            "error": None,
            **data,
        }

    def _failure(self, code, message, started_at, request_id, defaults=None):
        return {
            **(defaults or {}),
            "success": False,
            "schema_version": SCHEMA_VERSION,
            "request_id": request_id,
            "duration_ms": round((time.monotonic() - started_at) * 1000, 2),
            "error": {"code": code, "message": message},
        }

    @staticmethod
    def _apply_companies(company_ids):
        """Search the companies ticked in the company switcher. Controllers do
        not receive the web client context on their own; ids the user may not
        access are dropped rather than trusted."""
        if not isinstance(company_ids, (list, tuple)):
            return
        allowed = set(request.env.user.company_ids.ids)
        requested = [cid for cid in company_ids if isinstance(cid, int) and cid in allowed]
        if requested:
            request.update_context(allowed_company_ids=list(dict.fromkeys(requested)))

    @staticmethod
    def _clean_recent(recent):
        """Validated (model, id) pairs from browser history, newest first."""
        pairs = []
        for item in recent[:20] if isinstance(recent, list) else []:
            if (
                isinstance(item, dict) and isinstance(item.get("model"), str)
                and type(item.get("id")) is int and item["id"] > 0
            ):
                pairs.append((item["model"], item["id"]))
        return pairs

    def _execute(self, operation, callback, defaults=None, company_ids=None):
        started_at = time.monotonic()
        request_id = uuid.uuid4().hex
        try:
            if company_ids:
                self._apply_companies(company_ids)
            return self._success(callback(request_id), started_at, request_id)
        except RETRIED:
            # Odoo runs the request again.
            raise
        except (AccessError, MissingError) as exc:
            _logger.info("Global Search access refused operation=%s request_id=%s", operation, request_id)
            return self._failure("ACCESS_DENIED", str(exc), started_at, request_id, defaults)
        except UserError as exc:
            return self._failure("NOT_POSSIBLE", str(exc), started_at, request_id, defaults)
        except (TypeError, ValueError):
            _logger.info("Global Search invalid request operation=%s request_id=%s", operation, request_id)
            return self._failure(
                "INVALID_REQUEST", _("The search request is invalid."), started_at, request_id, defaults,
            )
        except Exception:  # noqa: BLE001 the palette shows this error itself
            _logger.exception("Global Search failure operation=%s request_id=%s", operation, request_id)
            return self._failure(
                "INTERNAL_ERROR",
                _("Global Search could not complete the request."),
                started_at,
                request_id,
                defaults,
            )

    @http.route("/prisma_global_search/search", type="jsonrpc", auth="user", methods=["POST"])
    def search(self, query="", limit=15, include_chain=False, current_model=None, recent=None,
               company_ids=None, **kwargs):
        def run(request_id):
            clean_query = (query or "").strip()
            safe_limit = max(1, min(int(limit) if limit else 15, 50))
            Period = request.env["global.search.period"]
            date_from, date_to = Period._current() or (None, None)
            response = request.env["global.search.manager"].execute_search(
                query=clean_query,
                limit=safe_limit,
                include_chain=bool(include_chain),
                current_model=current_model,
                recent=self._clean_recent(recent),
                date_from=date_from,
                date_to=date_to,
            )
            return {**response, "period": Period._payload()}

        return self._execute(
            "search",
            run,
            {"query": (query or ""), "results": [], "total_count": 0, "grouped_results": {}},
            company_ids=company_ids,
        )

    @http.route("/prisma_global_search/document_details", type="jsonrpc", auth="user", methods=["POST"])
    def document_details(self, model="", res_id=None, company_ids=None, **kwargs):
        def run(request_id):
            if not model or not res_id:
                raise ValueError(_("Choose a record first."))
            detail = request.env["global.search.manager"].get_document_details(model, int(res_id))
            if detail is None:
                return {"detail": None, "access_restricted": True}
            return {"detail": detail, "access_restricted": False}

        return self._execute("document_details", run, {"detail": None}, company_ids=company_ids)

    @http.route("/prisma_global_search/zero_query", type="jsonrpc", auth="user", methods=["POST"])
    def zero_query(self, recent=None, company_ids=None, **kwargs):
        def run(request_id):
            payload = request.env["global.search.manager"].get_zero_query_suggestions(
                recent=self._clean_recent(recent))
            return {**payload, "period": request.env["global.search.period"]._payload()}

        return self._execute(
            "zero_query",
            run,
            {
                "needs_attention": [],
                "financials": [],
                "recent_records": [],
            },
            company_ids=company_ids,
        )

    @http.route("/prisma_global_search/scope", type="jsonrpc", auth="user", methods=["POST"])
    def scope(self, scope="", **kwargs):
        """Remember whose work the start screen shows: mine, team or all."""
        return self._execute(
            "scope", lambda request_id: {"scope": request.env["global.search.work.scope"]._remember(scope)})

    @http.route("/prisma_global_search/period", type="jsonrpc", auth="user", methods=["POST"])
    def period(self, period="all", date_from=None, date_to=None, company_ids=None, **kwargs):
        """Remember the days that the start screen and every search show."""
        def run(request_id):
            Period = request.env["global.search.period"]
            Period._remember(period, date_from, date_to)
            return {"period": Period._payload()}

        return self._execute("period", run, company_ids=company_ids)

    @http.route("/prisma_global_search/history", type="jsonrpc", auth="user", methods=["POST"])
    def history(self, operation="", query="", found=None, answered_as=None, **kwargs):
        """Keep, pin, or forget one of the user's own searches."""
        def run(request_id):
            if operation in ("remember", "note") and found is not None:
                request.env["global.search.stat"]._note(query, found, answered_as)
            if operation == "note":
                return {"searches": request.env["global.search.history"].latest()}
            if operation not in ("remember", "pin", "unpin", "forget", "clear"):
                raise ValueError(_("Unknown operation: %s", operation))
            History = request.env["global.search.history"]
            if operation == "clear":
                History.clear()
            elif operation in ("pin", "unpin"):
                History.set_pinned(query, operation == "pin")
            else:
                getattr(History, operation)(query)
            return {"searches": History.latest()}

        return self._execute("history", run, {"searches": []})
