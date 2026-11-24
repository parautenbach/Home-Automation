"""Step and branch coverage for the YAML automations and scripts.

Home Assistant records a trace of every automation and script run, keyed by the
same config path mutate.py uses to break a step — "action/5/then/0" there is
"action.5.then.0" here. So the suite does not need instrumenting: run it, read
the traces out of `hass.data` as each test tears down, and the union of the
paths seen is the config the tests actually executed.

A trace element also carries the step's result, which is what makes branch
coverage possible: a condition records `result: true/false`, and an `if` or
`choose` records which way it went. Modelled the way coverage.py models a
branch — a point with the outcomes possible and the subset observed — so a
condition only ever seen true is partial, not covered.

What is counted as a step is exactly what mutate.py mutates, so the two tools
agree on the denominator. Conditions nested inside `not`/`or`, and the
condition lists of `choose` and `repeat`, are not steps but are branch points,
so they appear in the branch table only.
"""

import html
from collections import defaultdict
from pathlib import Path

from harness import PACKAGES, ROOTS, STEP_KEYS, describe_step, load_package, owner_of

# The trace path always uses the singular key, whichever spelling the YAML used.
TRACE_KEYS = {"actions": "action", "conditions": "condition", "triggers": "trigger"}


def _singular(key):
    return TRACE_KEYS.get(key, key)


# ---------------------------------------------------------------------------
# Enumerating the config
# ---------------------------------------------------------------------------


class Step:
    """One executable step, located in both the YAML and the trace."""

    def __init__(self, path, rel, key, owner, label, lines):
        self.path = path            # dotted config path, as mutate.py names it
        self.rel = rel              # path within the trace, slash separated
        self.key = key              # trace key, e.g. "automation.<id>"
        self.owner = owner
        self.label = label
        self.start, self.end = lines
        self.depth = path.count(".")


class Branch:
    """A point where execution can go more than one way.

    `possible` is every outcome the config declares; what a run took is read
    back off the trace element at `rel`.
    """

    def __init__(self, path, rel, key, owner, label, lines, possible):
        self.path = path
        self.rel = rel
        self.key = key
        self.owner = owner
        self.label = label
        self.start, self.end = lines
        self.possible = possible
        self.depth = path.count(".")


def enumerate_package(package, root=None):
    """Every step and branch point in a package, with its YAML line span."""
    source = ((root or PACKAGES) / f"{package}.yaml").read_text().splitlines()
    return enumerate_config(load_package(package, root), source)


def enumerate_config(config, source):
    """The same, for a config already loaded. Split out so it can be tested
    against a synthetic config instead of a package on disk."""
    spans = _LineSpans(config, source)

    steps = []
    branches = []
    for root in ROOTS:
        entries = config.get(root)
        if not entries:
            continue
        for index, entry in _root_entries(root, entries):
            item_id = entry.get("id") if root == "automation" else index
            if item_id is None:
                # No id means no trace is stored, so nothing can be attributed
                continue
            owner = owner_of([root, index], config)
            _walk(entry, [root, index], [], f"{root}.{item_id}", owner,
                  steps, branches, spans)
    return steps, branches


def _root_entries(root, entries):
    """(index, config) per automation or script, however the root is shaped."""
    if root == "script":
        return list(entries.items())
    return list(enumerate(entries))


def _walk(node, path, rel, key, owner, steps, branches, spans):
    if isinstance(node, dict):
        _branch_for(node, path, rel, key, owner, branches, spans)
        for config_key, value in node.items():
            here = path + [config_key]
            # The plural spellings are only the automation's own keys; "conditions"
            # deeper down is a real trace segment, under a `not` or a `choose`.
            trace_key = _singular(config_key) if not rel else config_key
            # `if:` is the one place the trace is deeper than the config: its
            # conditions sit under an extra "condition" segment.
            if config_key == "if":
                deeper = rel + ["if", "condition"]
            else:
                deeper = rel + [trace_key]
            if isinstance(value, list) and trace_key in STEP_KEYS:
                for i, step in enumerate(value):
                    steps.append(Step(
                        _dotted(here + [i]), "/".join(deeper + [str(i)]), key,
                        owner, f"{trace_key}[{i}] {describe_step(step)}",
                        spans.of(step, node),
                    ))
            _walk(value, here, deeper, key, owner, steps, branches, spans)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _walk(item, path + [i], rel + [str(i)], key, owner, steps, branches, spans)


def _branch_for(node, path, rel, key, owner, branches, spans):
    """Record the branch point this node is, if it is one."""
    dotted = _dotted(path)
    joined = "/".join(rel)
    lines = spans.of(node, None)

    def add(possible, label):
        branches.append(Branch(dotted, joined, key, owner, label, lines, possible))

    # and/or/not are not branch points themselves: they branch through the
    # conditions nested under them, which are recorded in their own right.
    if isinstance(node.get("condition"), str):
        if node["condition"] not in ("and", "or", "not"):
            add(("true", "false"), describe_step(node))
    elif "if" in node:
        add(("then",) + (("else",) if "else" in node else ()), "if:")
    elif "choose" in node:
        possible = tuple(str(i) for i in range(len(node["choose"])))
        if "default" in node:
            possible += ("default",)
        add(possible, "choose:")
    elif "repeat" in node:
        add(("ran", "skipped"), "repeat:")


def _dotted(path):
    return ".".join(str(part) for part in path)


class _LineSpans:
    """Where a loaded node came from in the file.

    HA's YAML loader hangs `__line__` on every dict, list and string it reads,
    which gives a node's first line but not its last. The last is inferred from
    the deepest line anywhere beneath the node, then extended over the lines that
    continue it.

    Indentation decides what continues it, not the next node's line. A mapping key
    carries no `__line__` of its own — a dict reports the line of its first child —
    so a key like `cancel_smoke_escalation:` is invisible to the loader, and a span
    that ran up to "the line before the next node" swallowed it, painting one
    script's header with the previous script's colour.
    """

    def __init__(self, config, source):
        self.source = source
        starts = set()
        _collect_lines(config, starts)
        self.boundaries = sorted(starts)

    def of(self, node, parent):
        start = _line_of(node)
        if start is None:
            start = _line_of(parent)
        if start is None:
            return (0, 0)
        deepest = set()
        _collect_lines(node, deepest)
        last = max(deepest, default=start)
        return (start, self._trim(start, self._extend(start, last)))

    def _extend(self, start, last):
        """Take in the lines that continue the node, by indentation.

        A node owns what is indented deeper than its own first line. The first
        line at or above that indentation belongs to something else: a sibling, or
        the key of whatever comes next.
        """
        own = self._indent(start)
        end = last
        while end < len(self.source):
            line = self.source[end]
            if line.strip() and self._indent(end + 1) <= own:
                break
            end += 1
        return end

    def _indent(self, line_number):
        line = self.source[line_number - 1]
        stripped = line.lstrip()
        # a sequence item is introduced by "- ", which indents its own content
        return len(line) - len(stripped)

    def _trim(self, start, end):
        """Hand back comment and blank lines to whatever comes next."""
        while end > start:
            line = self.source[end - 1].strip()
            if line and not line.startswith("#"):
                break
            end -= 1
        return end


def _line_of(node):
    line = getattr(node, "__line__", None)
    return line if isinstance(line, int) else None


def _collect_lines(node, into):
    line = _line_of(node)
    if line is not None:
        into.add(line)
    if isinstance(node, dict):
        for value in node.values():
            _collect_lines(value, into)
    elif isinstance(node, list):
        for item in node:
            _collect_lines(item, into)


# ---------------------------------------------------------------------------
# Harvesting what ran
# ---------------------------------------------------------------------------


class Observations:
    """What the suite executed, accumulated across every test.

    Keyed by trace key ("automation.<id>", "script.<name>") and the path within
    it, so nothing here needs to know which package an automation came from.
    """

    def __init__(self):
        self.executed = defaultdict(set)      # key -> {path}
        self.outcomes = defaultdict(set)      # (key, path) -> {outcome}
        self.runs = defaultdict(int)          # key -> runs seen

    def harvest(self, traces):
        """Fold one hass instance's stored traces in.

        Reads the TraceElement objects rather than as_extended_dict(): the dict
        serialises every variable snapshot of every step, which is a lot of work
        for data no report shows.
        """
        for key, bucket in traces.items():
            for trace in bucket.all_traces():
                elements = getattr(trace, "_trace", None)
                if not elements:
                    continue
                if not getattr(trace, "not_triggered", False):
                    self.runs[key] += 1
                paths = set(elements)
                self.executed[key] |= paths
                for path, trace_elements in elements.items():
                    for element in trace_elements:
                        self._outcome(key, path, getattr(element, "_result", None))
                # A `repeat` records no result of its own, so whether its body
                # ran is read off the paths beneath it.
                looped = {p.split("/repeat/sequence/")[0]
                          for p in paths if "/repeat/sequence/" in p}
                for path in paths:
                    self.outcomes[(key, path)].add(
                        "ran" if path in looped else "skipped"
                    )

    def _outcome(self, key, path, result):
        if not result:
            return
        if "result" in result and isinstance(result["result"], bool):
            self.outcomes[(key, path)].add("true" if result["result"] else "false")
        if "choice" in result:
            self.outcomes[(key, path)].add(str(result["choice"]))

    def taken(self, branch):
        """The declared outcomes of this branch that were observed."""
        seen = self.outcomes.get((branch.key, branch.rel), set())
        return tuple(outcome for outcome in branch.possible if outcome in seen)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _enclosing_step(path, by_path):
    """The step at this path, or the innermost step containing it."""
    parts = path.split(".")
    while parts:
        step = by_path.get(".".join(parts))
        if step is not None:
            return step
        parts.pop()
    return None


class PackageReport:
    """One package's steps and branches, scored against what ran."""

    def __init__(self, package, observations, root=None):
        self.package = package
        self.path = (root or PACKAGES) / f"{package}.yaml"
        self.source = self.path.read_text().splitlines()
        self.steps, self.branches = enumerate_package(package, root)

        self.partial = {}   # step path -> the branch that is only half taken
        for branch in self.branches:
            branch.taken = observations.taken(branch)
        for step in self.steps:
            step.covered = step.rel in observations.executed.get(step.key, ())
        self._mark_partial()

        self.missed = [step for step in self.steps if not step.covered]
        self.half = [branch for branch in self.branches
                     if branch.taken and len(branch.taken) < len(branch.possible)]
        self.line_status = self._line_status()

    def _mark_partial(self):
        """Pin each half-taken branch on the step it belongs to.

        A branch point is often a step in its own right — a condition step, an
        `if` — but the conditions of an `if` or a `choose` are not. Those count
        against the step enclosing them, the way coverage.py counts a branch
        against the statement it leaves.
        """
        by_path = {step.path: step for step in self.steps}
        for branch in self.branches:
            if not branch.taken or len(branch.taken) == len(branch.possible):
                continue
            step = _enclosing_step(branch.path, by_path)
            if step is not None:
                self.partial[step.path] = branch

    @property
    def covered(self):
        return sum(1 for step in self.steps
                   if step.covered and step.path not in self.partial)

    @property
    def partial_count(self):
        return sum(1 for step in self.steps if step.covered and step.path in self.partial)

    @property
    def outcomes_possible(self):
        return sum(len(branch.possible) for branch in self.branches)

    @property
    def outcomes_taken(self):
        return sum(len(branch.taken) for branch in self.branches)

    @property
    def percentage(self):
        """Steps and branch outcomes together, as coverage.py weights them."""
        total = len(self.steps) + self.outcomes_possible
        if not total:
            return 100.0
        hit = sum(1 for step in self.steps if step.covered) + self.outcomes_taken
        return 100.0 * hit / total

    def _line_status(self):
        """One status per source line: the innermost step or branch wins.

        A covered `if` wrapping an uncovered `then` has to read as uncovered on
        the inner lines, so deeper nodes are applied last.
        """
        status = {}
        nodes = sorted(
            [(step.depth, step.start, step.end, step) for step in self.steps]
            + [(b.depth, b.start, b.end, b) for b in self.branches],
            key=lambda item: item[0],
        )
        for _, start, end, node in nodes:
            if isinstance(node, Step):
                if not node.covered:
                    state = "missed"
                elif node.path in self.partial:
                    state = "partial"
                else:
                    state = "covered"
            else:
                if not node.taken:
                    continue  # the step it sits on already says "missed"
                state = "partial" if len(node.taken) < len(node.possible) else "covered"
            for line in range(start, end + 1):
                status[line] = state
        return status

    def branches_by_line(self):
        out = defaultdict(list)
        for branch in self.branches:
            out[branch.start].append(branch)
        return out


# ---------------------------------------------------------------------------
# The HTML report
# ---------------------------------------------------------------------------

STYLE = """
:root { color-scheme: light dark; }
body { font: 14px/1.5 -apple-system, "Helvetica Neue", Arial, sans-serif;
       margin: 0 auto; max-width: 1100px; padding: 1.5rem; color: #222;
       background: #fff; }
h1 { font-size: 1.4rem; margin: 0 0 .25rem; }
h2 { font-size: 1.05rem; margin: 2rem 0 .5rem; }
p.lede { color: #666; margin: 0 0 1.5rem; }
a { color: #1a5fb4; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: right; padding: .3rem .5rem; border-bottom: 1px solid #e5e5e5; }
th:first-child, td:first-child { text-align: left; }
th { font-weight: 600; color: #555; border-bottom: 2px solid #ccc; }
tr.total td { font-weight: 600; border-top: 2px solid #ccc; border-bottom: none; }
td.pct { font-variant-numeric: tabular-nums; }
.bar { display: inline-block; height: .55rem; width: 90px; background: #eee;
       border-radius: 3px; overflow: hidden; vertical-align: middle; }
.bar i { display: block; height: 100%; background: #4caf50; }
.cold { color: #999; }
table.src { font: 12px/1.45 "SF Mono", Menlo, Consolas, monospace; margin-top: .5rem; }
table.src td { border: none; padding: 0 .5rem; text-align: left; white-space: pre; }
table.src td.ln { text-align: right; color: #aaa; width: 4rem; user-select: none;
                  border-right: 1px solid #e5e5e5; }
table.src td.ln a { color: #aaa; text-decoration: none; }
tr.covered td.code { background: #e9f7ea; }
tr.partial td.code { background: #fff6da; }
tr.missed  td.code { background: #fdeaea; }
tr.covered td.ln { border-right: 3px solid #4caf50; }
tr.partial td.ln { border-right: 3px solid #e6a700; }
tr.missed  td.ln { border-right: 3px solid #e05252; }
tr:target td.code { outline: 2px solid #1a5fb4; }
.badge { display: inline-block; margin-left: 1rem; padding: 0 .4rem; border-radius: 3px;
         font-size: 11px; background: #eee; color: #555; white-space: nowrap; }
.badge.half { background: #ffe9a8; color: #6b4e00; }
.badge.none { background: #f6d2d2; color: #7a1f1f; }
.controls { margin: 1rem 0 0; color: #666; }
.owner { margin: 0; color: #444; }
ul.missing { margin: .2rem 0 1rem; padding-left: 1.2rem; }
ul.missing li { color: #555; }
body.only-gaps table.src tr.covered, body.only-gaps table.src tr.plain { display: none; }
@media (prefers-color-scheme: dark) {
  body { background: #16181c; color: #d8d8d8; }
  a { color: #7aa7e8; }
  th { color: #aaa; border-bottom-color: #444; }
  th, td { border-bottom-color: #2b2e34; }
  tr.total td { border-top-color: #444; }
  .bar { background: #2b2e34; }
  table.src td.ln { border-right-color: #2b2e34; }
  tr.covered td.code { background: #18301c; }
  tr.partial td.code { background: #322c12; }
  tr.missed  td.code { background: #3a1d1d; }
  .badge { background: #2b2e34; color: #bbb; }
  .badge.half { background: #4a3c10; color: #f0d98a; }
  .badge.none { background: #4a1f1f; color: #f0b0b0; }
  .owner, ul.missing li, p.lede, .controls { color: #9a9a9a; }
}
"""

SCRIPT = """
document.addEventListener('change', function (event) {
  if (event.target.id === 'only-gaps') {
    document.body.classList.toggle('only-gaps', event.target.checked);
  }
});
"""


def write_report(reports, destination):
    """Write index.html plus a page per package. Returns the index path."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for report in reports:
        (destination / f"{report.package}.html").write_text(_package_page(report))
    index = destination / "index.html"
    index.write_text(_index_page(reports))
    return index


def _page(title, body):
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{html.escape(title)}</title>\n<style>{STYLE}</style>\n"
        f"</head>\n<body>\n{body}\n<script>{SCRIPT}</script>\n</body>\n</html>\n"
    )


def _bar(percentage):
    return f'<span class="bar"><i style="width:{percentage:.0f}%"></i></span>'


def _index_page(reports):
    # Worst first: the point of the report is what is not covered.
    ordered = sorted(reports, key=lambda report: (report.percentage, -len(report.missed)))
    rows = []
    for report in ordered:
        cold = ' class="cold"' if not report.outcomes_taken and not report.covered else ""
        rows.append(
            f"<tr{cold}><td><a href=\"{report.package}.html\">{report.package}.yaml</a></td>"
            f"<td>{len(report.steps)}</td><td>{report.covered}</td>"
            f"<td>{report.partial_count}</td><td>{len(report.missed)}</td>"
            f"<td>{report.outcomes_possible}</td><td>{report.outcomes_taken}</td>"
            f"<td>{report.outcomes_possible - report.outcomes_taken}</td>"
            f"<td class=\"pct\">{report.percentage:.0f}% {_bar(report.percentage)}</td></tr>"
        )
    steps = sum(len(report.steps) for report in reports)
    covered = sum(report.covered for report in reports)
    partial = sum(report.partial_count for report in reports)
    missed = sum(len(report.missed) for report in reports)
    possible = sum(report.outcomes_possible for report in reports)
    taken = sum(report.outcomes_taken for report in reports)
    overall = 100.0 * (steps - missed + taken) / (steps + possible) if steps else 100.0
    rows.append(
        f"<tr class=\"total\"><td>{len(reports)} packages</td><td>{steps}</td>"
        f"<td>{covered}</td><td>{partial}</td><td>{missed}</td><td>{possible}</td>"
        f"<td>{taken}</td><td>{possible - taken}</td>"
        f"<td class=\"pct\">{overall:.0f}% {_bar(overall)}</td></tr>"
    )
    body = (
        "<h1>YAML coverage</h1>\n"
        "<p class=\"lede\">Steps of the automations and scripts in "
        "<code>home_assistant/packages/</code> that the test suite executed, from the "
        "traces Home Assistant recorded as it ran them. Branches are condition "
        "outcomes: a condition only ever seen one way is half taken.</p>\n"
        "<p class=\"lede\">A step is one entry of an <code>action</code>, "
        "<code>condition</code>, <code>sequence</code>, <code>then</code>, "
        "<code>else</code> or <code>default</code> list. Nothing else in a package "
        "counts towards these totals: not template sensors or their Jinja, not "
        "<code>input_*</code> helpers, timers or other entity definitions, and not an "
        "automation\u2019s own triggers. A package can read 100% while most of its "
        "logic has never been exercised.</p>\n"
        "<table>\n<tr><th>Package</th><th>Steps</th><th>Covered</th><th>Partial</th>"
        "<th>Missed</th><th>Branches</th><th>Taken</th><th>Missing</th>"
        "<th>Coverage</th></tr>\n" + "\n".join(rows) + "\n</table>\n"
    )
    return _page("YAML coverage", body)


def _package_page(report):
    body = [
        f"<h1>{report.package}.yaml</h1>",
        f"<p class=\"lede\"><a href=\"index.html\">All packages</a> &middot; "
        f"{len(report.steps)} steps, {report.covered} covered, "
        f"{report.partial_count} partial, {len(report.missed)} missed &middot; "
        f"{report.outcomes_taken}/{report.outcomes_possible} branch outcomes taken "
        f"&middot; {report.percentage:.0f}%</p>",
        _missing_section(report),
        _branch_section(report),
        "<h2>Source</h2>",
        "<p class=\"controls\"><label><input type=\"checkbox\" id=\"only-gaps\"> "
        "Show only partial and uncovered lines</label></p>",
        _source_table(report),
    ]
    return _page(f"{report.package}.yaml — YAML coverage", "\n".join(body))


def _missing_section(report):
    if not report.missed:
        return "<h2>Not covered</h2>\n<p class=\"lede\">Every step ran.</p>"
    by_owner = defaultdict(list)
    for step in report.missed:
        by_owner[step.owner].append(step)
    total = defaultdict(int)
    for step in report.steps:
        total[step.owner] += 1
    # Whole automations nothing ever set up come first, and as one line each:
    # listing their every step only buries the partial misses.
    whole = [owner for owner, steps in by_owner.items() if len(steps) == total[owner]]
    out = ["<h2>Not covered</h2>"]
    if whole:
        out.append("<p class=\"owner\">Never executed at all:</p><ul class=\"missing\">")
        for owner in sorted(whole, key=lambda owner: -total[owner]):
            line = by_owner[owner][0].start
            out.append(f"<li><a href=\"#L{line}\">{html.escape(str(owner))}</a> "
                       f"&mdash; {total[owner]} steps</li>")
        out.append("</ul>")
    partly = [owner for owner in by_owner if owner not in whole]
    for owner in sorted(partly, key=lambda owner: -len(by_owner[owner])):
        out.append(f"<p class=\"owner\">{html.escape(str(owner))} &mdash; "
                   f"{len(by_owner[owner])} of {total[owner]} steps:</p>"
                   "<ul class=\"missing\">")
        for step in by_owner[owner]:
            out.append(f"<li><a href=\"#L{step.start}\">line {step.start}</a> "
                       f"<code>{html.escape(step.path)}</code> "
                       f"{html.escape(step.label)}</li>")
        out.append("</ul>")
    return "\n".join(out)


def _branch_section(report):
    if not report.half:
        return ""
    rows = []
    for branch in sorted(report.half, key=lambda branch: branch.start):
        missing = [outcome for outcome in branch.possible if outcome not in branch.taken]
        rows.append(
            f"<tr><td>{html.escape(str(branch.owner))}</td>"
            f"<td><a href=\"#L{branch.start}\">{branch.start}</a></td>"
            f"<td>{html.escape(branch.label)}</td>"
            f"<td>{', '.join(branch.taken)}</td>"
            f"<td>{', '.join(missing)}</td></tr>"
        )
    return ("<h2>Half-taken branches</h2>\n<table>\n"
            "<tr><th>Automation or script</th><th>Line</th><th>Branch</th>"
            "<th>Taken</th><th>Never</th></tr>\n" + "\n".join(rows) + "\n</table>")


def _source_table(report):
    branches = report.branches_by_line()
    rows = []
    for number, text in enumerate(report.source, 1):
        state = report.line_status.get(number, "plain")
        badge = _badges(branches.get(number, ()))
        rows.append(
            f"<tr id=\"L{number}\" class=\"{state}\">"
            f"<td class=\"ln\"><a href=\"#L{number}\">{number}</a></td>"
            f"<td class=\"code\">{html.escape(text) or ' '}{badge}</td></tr>"
        )
    return "<table class=\"src\">\n" + "\n".join(rows) + "\n</table>"


def _badges(branches):
    out = []
    for branch in branches:
        possible = "/".join(branch.possible)
        if not branch.taken:
            out.append(f'<span class="badge none">never taken ({possible})</span>')
        elif len(branch.taken) < len(branch.possible):
            missing = [o for o in branch.possible if o not in branch.taken]
            out.append(f'<span class="badge half">only {"/".join(branch.taken)}, '
                       f'never {"/".join(missing)}</span>')
        else:
            out.append(f'<span class="badge">{possible}</span>')
    return "".join(out)
