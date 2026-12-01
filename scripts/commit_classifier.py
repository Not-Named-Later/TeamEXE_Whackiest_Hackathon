#!/usr/bin/env python3
"""prepare-commit-msg helper: classify staged changes into wHACKiest prefixes.

Works offline with heuristics. If GEMINI_API_KEY is set, Gemini refines
the prefix + description using the real diff.
"""
import json, os, re, subprocess, sys, urllib.request

PREFIXES = ["whack", "unbreak", "polish", "brainwave", "experiment",
            "blueprint", "scribble", "tune", "checkpoint"]
MSG_RE = re.compile(r"^(%s): .{3,}" % "|".join(PREFIXES))

VERBS = {"whack": "add", "unbreak": "fix issue in", "polish": "improve",
         "brainwave": "implement", "experiment": "try out", "blueprint": "restructure",
         "scribble": "update docs for", "tune": "optimize", "checkpoint": "add tests for"}

PATH_RULES = {
    "scribble": r"\.(md|rst)$|(^|/)docs?/|readme|changelog",
    "checkpoint": r"(^|/)(tests?|__tests__)/|(^|/)test_|_test\.|\.spec\.|\.test\.",
    "polish": r"\.(css|scss|sass|less|html|svg|jsx|tsx|vue|svelte)$|(^|/)(components?|styles?|ui)/",
    "brainwave": r"\.ipynb$|(^|/)(models?|ml|ai|training)/|train|inference",
    "experiment": r"(^|/)(experiments?|prototypes?|sandbox|poc|playground)/",
}
CONTENT_RULES = {
    "brainwave": r"\b(torch|tensorflow|keras|sklearn|transformers|openai|anthropic|embedding|llm|fit)\b",
    "unbreak": r"\b(fix|bug|crash|error|exception|null|undefined|timeout|hotfix)\b",
    "tune": r"\b(cache|optimi[sz]e|memoi[sz]e|latency|performance|lazy|batch|index)\b",
    "polish": r"\b(color|padding|margin|font|responsive|layout|animation|tailwind)\b",
    "checkpoint": r"\b(assert|expect|describe|pytest|unittest)\b",
    "experiment": r"\b(experiment|prototype|poc|spike)\b",
}


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout


def staged_files():
    out = []
    for line in git("diff", "--cached", "--name-status", "-M").splitlines():
        parts = line.split("\t")
        out.append((parts[0][0], parts[-1]))
    return out


def classify(files, diff):
    s = {p: 0.0 for p in PREFIXES}
    for status, path in files:
        low = path.lower()
        for cat, rx in PATH_RULES.items():
            if re.search(rx, low):
                s[cat] += 3
        if status == "R":
            s["blueprint"] += 3
        if status == "A" and not re.search(PATH_RULES["scribble"] + "|" + PATH_RULES["checkpoint"], low):
            s["whack"] += 2
    added = "\n".join(l[1:] for l in diff.splitlines()
                      if l.startswith("+") and not l.startswith("+++")).lower()
    for cat, rx in CONTENT_RULES.items():
        s[cat] += min(len(set(re.findall(rx, added))), 3)
    if not any(s.values()):
        s["whack"] = 1
    return sorted(s.items(), key=lambda kv: -kv[1])


def describe(prefix, files):
    names = [os.path.splitext(os.path.basename(p))[0] for _, p in files]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    return f"{VERBS[prefix]} {shown}"


def ask_llm(diff, files, ranked):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    hint = ", ".join(f"{p}={s:g}" for p, s in ranked if s > 0)
    prompt = (
        "Write ONE git commit message line for this staged diff.\n"
        f"Format: <prefix>: <short lowercase description>. Allowed prefixes: {', '.join(PREFIXES)}.\n"
        "whack=new feature, unbreak=bug fix, polish=UI/UX, brainwave=AI/ML, experiment=prototype, "
        "blueprint=architecture/refactor, scribble=docs, tune=performance, checkpoint=tests.\n"
        f"Heuristic scores (hint only): {hint}\nFiles: {[p for _, p in files]}\n"
        f"Diff:\n{diff[:12000]}\n\nReply with the single line only."
    )
    model = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"maxOutputTokens": 2000, "temperature": 0.2}}).encode()
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=body, headers={"x-goog-api-key": key, "content-type": "application/json"})
    try:
        data = json.load(urllib.request.urlopen(req, timeout=20))
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        line = text.strip().splitlines()[0].strip()
        return line if MSG_RE.match(line) else None
    except Exception:
        return None


def main():
    msg_file = sys.argv[1]
    source = sys.argv[2] if len(sys.argv) > 2 else ""
    if source in ("message", "merge", "squash", "commit"):
        return
    existing = open(msg_file).read()
    if any(l.strip() and not l.startswith("#") for l in existing.splitlines()):
        return
    files = staged_files()
    if not files:
        return
    diff = git("diff", "--cached", "-U0")[:30000]
    ranked = classify(files, diff)
    top, top_score = ranked[0]
    close = [p for p, s in ranked[1:4] if s > 0 and s >= top_score * 0.6]
    suggestion = ask_llm(diff, files, ranked) or f"{top}: {describe(top, files)}"

    notes = ["", "# --- wHACKiest commit assistant ---",
             "# Edit the first line or replace it. Lines starting with # are ignored."]
    if close:
        notes.append("# Mixed change. Also plausible: " + ", ".join(close) +
                     " -> consider splitting (git reset; git add -p).")
    if top_score < 3:
        notes.append("# Low confidence - double-check the prefix.")
    notes.append("# Scores: " + ", ".join(f"{p}={s:g}" for p, s in ranked if s > 0))
    with open(msg_file, "w") as f:
        f.write(suggestion + "\n" + "\n".join(notes) + "\n" + existing)


if __name__ == "__main__":
    main()
