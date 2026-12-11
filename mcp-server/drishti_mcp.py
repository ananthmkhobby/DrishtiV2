"""
Drishti MCP server: lets an assistant (Claude) set a child's homework, or a concept to learn, in Drishti.

A parent or guardian forwards a WhatsApp message or a PDF to the assistant. The assistant reads it,
works out each question's solution, and calls `add_homework`. Or the guardian names something the
child should learn, and the assistant calls `add_concept`. When the child opens the tablet and taps
their name, Drishti is ready to guide them.

Config (environment):
  DRISHTI_URL       backend base URL           default http://localhost:8000/v1
  DRISHTI_EMAIL     the guardian's login email   required
  DRISHTI_PASSWORD  the guardian's password      required

Run:  python drishti_mcp.py        (stdio transport)
"""
import os
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

BASE = os.environ.get("DRISHTI_URL", "http://localhost:8000/v1").rstrip("/")

mcp = FastMCP(
    "drishti",
    instructions=(
        "Drishti guides a child through homework and through learning new concepts. "
        "To teach a concept (no questions given), call add_concept with the topic. "
        "To add homework: read the message or PDF, "
        "split it into questions, SOLVE each one yourself, then call add_homework with the "
        "question text AND your worked solution_steps, final_answer and likely common_mistakes. "
        "Drishti uses those to judge the child's handwritten work, so do not leave them out."
    ),
)


class DrishtiError(Exception):
    """Readable error for the assistant (shown as the tool result)."""


class _Api:
    def __init__(self) -> None:
        self._token: str | None = None
        self._http = httpx.Client(base_url=BASE, timeout=30)

    def _login(self) -> None:
        email, password = os.environ.get("DRISHTI_EMAIL"), os.environ.get("DRISHTI_PASSWORD")
        if not email or not password:
            raise DrishtiError("Set DRISHTI_EMAIL and DRISHTI_PASSWORD for the MCP server.")
        r = self._http.post("/auth/login", json={"email": email, "password": password})
        if r.status_code != 200:
            raise DrishtiError("Drishti login failed. Check DRISHTI_EMAIL and DRISHTI_PASSWORD.")
        self._token = r.json()["access_token"]

    def call(self, method: str, path: str, **kw: Any) -> Any:
        for attempt in (0, 1):
            if self._token is None:
                self._login()
            try:
                r = self._http.request(method, path, headers={"Authorization": f"Bearer {self._token}"}, **kw)
            except httpx.HTTPError as e:
                raise DrishtiError(f"Can't reach Drishti at {BASE}: {e}") from e
            if r.status_code == 401 and attempt == 0:
                self._token = None  # expired: log in again once
                continue
            if r.status_code >= 400:
                try:
                    msg = r.json().get("message") or r.text
                except ValueError:
                    msg = r.text
                raise DrishtiError(f"Drishti said: {msg}")
            return r.json() if r.content else None
        raise DrishtiError("Drishti login kept failing.")


api = _Api()


def resolve_child(children: list[dict], name: str) -> dict:
    """Case-insensitive exact match on the child's name."""
    hits = [c for c in children if c["name"].strip().lower() == name.strip().lower()]
    if len(hits) == 1:
        return hits[0]
    known = ", ".join(c["name"] for c in children) or "none yet"
    if not hits:
        raise DrishtiError(f"No child called '{name}'. Children: {known}. Use add_child first.")
    raise DrishtiError(f"More than one child called '{name}'.")


@mcp.tool()
def list_children() -> list[dict]:
    """List the children in this family (name, grade, whether a PIN is set)."""
    return api.call("GET", "/children")


@mcp.tool()
def add_child(name: str, grade: str | None = None, pin: str | None = None, avatar: str | None = None) -> dict:
    """Add a child profile. pin is an optional 4-6 digit code so a sibling can't open their homework.
    avatar is one of: star, rocket, fox, owl, turtle, robot, cat, dino."""
    body: dict[str, Any] = {"name": name}
    if grade:
        body["grade"] = grade
    if pin:
        body["pin"] = pin
    if avatar:
        body["avatar"] = avatar
    return api.call("POST", "/children", json=body)


@mcp.tool()
def add_homework(
    title: str,
    subject: str,
    questions: list[dict],
    child: str | None = None,
    grade: str | None = None,
    due_on: str | None = None,
) -> dict:
    """Add one homework so the child can start it on the tablet.

    child: the child's name; leave empty if every child in the family should see it.
    due_on: optional date, YYYY-MM-DD.
    questions: a list, in order. Each item has:
      text            (required) the question exactly as the child should read it
      solution_steps  list of short strings: YOUR worked solution, one step each
      final_answer    the final answer as plain text
      common_mistakes list of mistakes a child is likely to make on this question
      topic, difficulty ('easy'|'medium'|'hard'),
      answer_domain   ('numeric'|'algebraic'|'conceptual'|'diagram'|'other')
    Drishti judges the child's handwritten steps against solution_steps and final_answer,
    so always include them. For essay or reading questions, put the key points in solution_steps.
    """
    body: dict[str, Any] = {"title": title, "subject": subject, "questions": questions}
    if grade:
        body["grade"] = grade
    if due_on:
        body["due_on"] = due_on
    if child:
        body["child_id"] = resolve_child(api.call("GET", "/children"), child)["id"]
    return api.call("POST", "/homework", json=body)


@mcp.tool()
def add_concept(topic: str, subject: str, child: str | None = None, count: int = 4) -> dict:
    """Set a concept for the child to learn, e.g. topic "Adding fractions", subject "Maths".
    Drishti writes a short lesson at the child's grade and `count` (1-8) practice questions,
    then checks the child's answers like homework.
    child: the child's name; leave empty if every child in the family should see it."""
    body: dict[str, Any] = {"topic": topic, "subject": subject, "count": count}
    if child:
        body["child_id"] = resolve_child(api.call("GET", "/children"), child)["id"]
    return api.call("POST", "/concepts", json=body)


@mcp.tool()
def list_homework(child: str | None = None) -> dict:
    """List homework and concepts (kind) and each child's progress (new / in_progress / done)."""
    params = {}
    if child:
        params["child_id"] = resolve_child(api.call("GET", "/children"), child)["id"]
    return api.call("GET", "/homework", params=params)


@mcp.tool()
def child_progress(child: str) -> dict:
    """Per homework and question: solved or not, number of attempts, and the misconceptions
    the child ran into. Use it to tell the guardian where their child struggled."""
    c = resolve_child(api.call("GET", "/children"), child)
    return api.call("GET", f"/children/{c['id']}/progress")


@mcp.tool()
def link_tablet() -> dict:
    """Make a one-time code (valid 15 minutes). Type it into the Drishti app on the
    child's tablet once to link that tablet to this family."""
    return api.call("POST", "/family/link-code")


if __name__ == "__main__":
    mcp.run()
