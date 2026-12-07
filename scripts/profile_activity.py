import json
import os
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode


START = "<!-- activity:start -->"
END = "<!-- activity:end -->"


def api(endpoint, *args):
    return json.loads(subprocess.check_output(["gh", "api", "--method", "GET", endpoint, *args], text=True))


def search_link(query, kind):
    return "https://github.com/search?" + urlencode({"q": query, "type": kind})


def search(endpoint, query, fields, **params):
    args = [flag for k, v in params.items() for flag in ("-f", f"{k}={v}")]
    result = api(f"search/{endpoint}", "-f", f"q={query}", *args, "--jq", fields)
    if result["incomplete_results"]:
        raise RuntimeError(f"GitHub returned an incomplete search for {query}")
    return result


def commit_window(owner, period):
    query = f"is:public author:{owner} author-date:{period}"
    fields = "{total_count, incomplete_results, hits: [.items[] | [.commit.author.date, .repository.id]]}"
    first = search("commits", query, fields, per_page=100)
    total = first["total_count"]
    link = search_link(query, "commits")
    # GitHub exposes the full total but only the first 1,000 individual search hits.
    if total > 1000:
        return link, (total, None, None)
    hits = first["hits"]
    for page in range(2, (total + 99) // 100 + 1):
        hits.extend(search("commits", query, fields, per_page=100, page=page)["hits"])
    if len(hits) != total:
        raise RuntimeError(f"Commit results changed while reading {period}")
    days = {datetime.fromisoformat(stamp).astimezone(timezone.utc).date() for stamp, _ in hits}
    return link, (total, len(days), len({repo for _, repo in hits}))


def snapshot(owner: str, through: date) -> str:
    periods = [f"{end - timedelta(days=29)}..{end}" for end in (through, through - timedelta(days=30))]
    links, windows = zip(*(commit_window(owner, period) for period in periods))
    lines = [f"| Public activity | [Last 30 days]({links[0]}) | [Prior 30 days]({links[1]}) |", "| :--- | ---: | ---: |"]
    for label, values in zip(("Commits", "Days with a commit", "Repos I committed to"), zip(*windows)):
        cells = ["n/a" if n is None else f"{n:,}" for n in values]
        lines.append(f"| {label} | {' | '.join(cells)} |")
    for label, qualifier, kind in (("Pull requests opened", "is:pr", "pullrequests"), ("Issues opened", "is:issue", "issues")):
        queries = [f"is:public author:{owner} {qualifier} created:{period}" for period in periods]
        counts = [search("issues", q, "{total_count, incomplete_results}", per_page=1)["total_count"] for q in queries]
        if any(counts):
            cells = [f"[{n:,}]({search_link(q, kind)})" for n, q in zip(counts, queries)]
            lines.append(f"| {label} | {' | '.join(cells)} |")
    if any(w[1] is None for w in windows):
        lines.extend(("", "GitHub limits detailed search results to 1,000 commits per window; only the total is available above that."))

    pages = api(f"users/{owner}/repos?type=owner&per_page=100", "--paginate", "--slurp")
    languages = Counter(
        repo["language"] for page in pages for repo in page
        if not repo["private"] and not repo["fork"] and repo["name"].casefold() != owner.casefold() and repo["language"]
    )
    if languages:
        leaders = sorted(languages.items(), key=lambda item: (-item[1], item[0].casefold()))[:4]
        counts = ", ".join(f"{name} ({count})" for name, count in leaders)
        lines.extend(("", f"Most common repo languages (excluding forks and this profile): {counts}."))
    workflow = f"https://github.com/{owner}/{owner}/actions/workflows/profile-activity.yml"
    lines.extend(("", f"Through {through:%d %b %Y} (UTC). Commits count public default branches. [Updated daily by GitHub Actions]({workflow})."))
    return "\n".join(lines)


def with_activity(readme: str, block: str) -> str:
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise ValueError("Expected one activity section in README.md")
    intro, rest = readme.split(START)
    _, footer = rest.split(END)
    return f"{intro}{START}\n\n{block}\n\n{END}{footer}"


if __name__ == "__main__":
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    stats = snapshot(os.environ["GITHUB_REPOSITORY_OWNER"], yesterday)
    sys.stdout.write(with_activity(Path("README.md").read_text(encoding="utf-8"), stats))
