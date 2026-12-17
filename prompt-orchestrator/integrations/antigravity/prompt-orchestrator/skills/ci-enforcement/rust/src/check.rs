//! The module ports check.py for the subcommands `rules`, `prose` and `text`.
//!
//! The function names follow check.py. Where Python raises SystemExit with a string, the
//! functions return `Stop::Usage` (exit code 2). Where Python would end with a traceback,
//! the functions return `Stop::Crash` (exit code 1).

use crate::pyre::{Re, DOTALL, IGNORECASE, MULTILINE};
use crate::{addendum_a, banned, draft, py, ui_strings};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::LazyLock;

pub const EDIT_GATES: &[&str] = &[
    "prose.em-dash",
    "prose.en-dash-separator",
    "prose.banned-opener",
    "prose.banned-phrase",
    "prose.spaced-dash",
    "prose.x-not-y",
    "prose.inline-list-colon",
    "prose.back-reference",
    "prose.quantifier",
    "prose.aphorism",
    "prose.exemption-marker",
    "prose.opening-article",
];

/// The checker ids of CHECKERS in check.py. The registry names the ids once.
pub const CHECKERS: &[&str] = &[
    "prose.em-dash",
    "prose.en-dash-separator",
    "prose.banned-opener",
    "prose.banned-phrase",
    "prose.ai-tell",
    "prose.spaced-dash",
    "prose.x-not-y",
    "prose.inline-list-colon",
    "prose.opening-article",
    "prose.back-reference",
    "prose.quantifier",
    "prose.sequence-word",
    "prose.aphorism",
    "prose.precision",
    "prose.exemption-marker",
    "repo.protection",
    "prose.message",
    "attribution.commit",
    "attribution.pr",
    "commits.identity",
    "models.allowlist",
    "models.agent-tier",
    "ui.axe",
    "ui.target-size",
    "ui.reflow",
    "secrets.pattern",
    "unicode.invisible",
];

/// The guard ids of GUARDS in guard.py. The parity test compares the list with the Python dictionary.
pub const GUARDS: &[&str] = &[
    "guard.admin-merge",
    "guard.no-verify",
    "guard.force-push-protected",
    "guard.protection-change",
    "guard.prose-edit",
    "guard.prose-message",
    "guard.prose-bash-write",
    "guard.prose-display",
];

pub const PROSE_SUFFIXES: &[&str] = &[".md", ".mdx", ".markdown", ".txt", ".rst"];
pub const CODE_SUFFIXES: &[&str] = &[
    ".py", ".js", ".cjs", ".mjs", ".ts", ".tsx", ".jsx", ".sh", ".bash", ".zsh", ".rb", ".go", ".rs", ".java", ".kt",
    ".swift", ".c", ".h", ".cpp", ".cs", ".php", ".sql", ".yml", ".yaml", ".toml", ".ps1", ".lua",
];
pub const DEFAULT_EXCLUDES: &[&str] = &[
    ".agents/*",
    ".claude/*",
    ".opencode/*",
    ".cursor/*",
    ".codex/*",
    ".gemini/*",
    ".windsurf/*",
    ".kiro/*",
    "*/.agents/*",
    "*/.claude/*",
    "*/.opencode/*",
    "*/.cursor/*",
    "*/.codex/*",
    "*/.gemini/*",
    "*/.windsurf/*",
    "*/.kiro/*",
    "*/integrations/*",
    "*/harness/dist/*",
    "*/node_modules/*",
    "node_modules/*",
    "*/fixtures/*",
    "*CHANGELOG*",
    "packs/*/skills/*",
    "*/packs/*/skills/*",
    "packs/*/package/*",
    "*/packs/*/package/*",
];
pub const BANNED_OPENERS: &[&str] = &[
    "Let's",
    "In order to",
    "It's worth noting",
    "Needless to say",
    "At the end of the day",
    "It goes without saying",
    "Simply put",
];
pub const LAYERS: &[&str] = &["guidance", "pre-action", "post-action", "merge"];

/// The reasons that a command stops before the report.
#[derive(Debug)]
pub enum Stop {
    /// Python raises `SystemExit("message")`. The message goes to stderr, and the exit code is 2.
    Usage(String),
    /// Python ends with an unhandled exception. The exit code is 1.
    Crash(String),
    /// Python raises `SystemExit(code)`.
    Code(i32),
}

pub type Result<T> = std::result::Result<T, Stop>;

#[derive(Debug, Clone)]
pub struct Finding {
    pub checker: String,
    pub where_: String,
    pub message: String,
    pub line: usize,
}

impl Finding {
    pub fn new(checker: &str, where_: &str, message: impl Into<String>, line: usize) -> Finding {
        Finding {
            checker: checker.to_string(),
            where_: where_.to_string(),
            message: message.into(),
            line,
        }
    }
}

pub type Rule = HashMap<String, String>;

static REGISTRY_LINE: LazyLock<Re> = LazyLock::new(|| Re::new(r#"^\s*(-\s+)?([a-z][a-z_-]*):\s+(".*")$"#, 0));

/// `load_registry` reads the list under `rules` with flat mappings and double-quoted values.
pub fn load_registry(path: &Path) -> Result<Vec<Rule>> {
    let bytes = std::fs::read(path).map_err(|e| Stop::Crash(format!("{}: {e}", path.display())))?;
    let text = py::universal_newlines(&py::decode(&bytes));
    let mut rules: Vec<Rule> = Vec::new();
    let mut seen_root = false;
    for (index, raw) in py::splitlines(&text).into_iter().enumerate() {
        let number = index + 1;
        let line = if py::lstrip(raw).starts_with('#') {
            ""
        } else {
            py::strip_end(raw.split_once(" #").map(|(head, _)| head).unwrap_or(raw))
        };
        if py::strip(line).is_empty() {
            continue;
        }
        if line == "rules:" {
            seen_root = true;
            continue;
        }
        let caps = REGISTRY_LINE.captures(line);
        let Some(caps) = caps.filter(|_| seen_root) else {
            return Err(Stop::Crash(format!(
                "ValueError: {}:{number}: outside the supported subset: {}",
                path.display(),
                py::repr(raw)
            )));
        };
        if caps.get(1).is_some() {
            rules.push(Rule::new());
        }
        let Some(current) = rules.last_mut() else {
            return Err(Stop::Crash(format!(
                "ValueError: {}:{number}: key before the first list item",
                path.display()
            )));
        };
        let value: String = serde_json::from_str(caps.text(3).unwrap())
            .map_err(|e| Stop::Crash(format!("JSONDecodeError: {}:{number}: {e}", path.display())))?;
        current.insert(caps.text(2).unwrap().to_string(), value);
    }
    Ok(rules)
}

fn py_list(items: &[&str]) -> String {
    format!("[{}]", items.iter().map(|s| py::repr(s)).collect::<Vec<_>>().join(", "))
}

/// `registry_problems` finds a gate rule without a checker, a checker without a rule, an unknown
/// checker, a duplicate id and a bad field.
pub fn registry_problems(rules: &[Rule], known: &BTreeSet<String>) -> Result<Vec<String>> {
    let fields = [
        "id",
        "rule",
        "source",
        "checker",
        "scope",
        "enforcement",
        "runs",
        "layer",
    ];
    let mut problems = Vec::new();
    let mut ids: HashSet<String> = HashSet::new();
    let mut used: BTreeMap<String, String> = BTreeMap::new();
    let mut sorted_layers: Vec<&str> = LAYERS.to_vec();
    sorted_layers.sort();
    for rule in rules {
        let rid = rule.get("id").map(String::as_str).unwrap_or("?");
        let mut missing: Vec<&str> = fields.iter().copied().filter(|f| !rule.contains_key(*f)).collect();
        missing.sort();
        if !missing.is_empty() {
            problems.push(format!("{rid}: missing {}", py_list(&missing)));
        }
        if !ids.insert(rid.to_string()) {
            problems.push(format!("{rid}: duplicate id"));
        }
        let get = |key: &str| rule.get(key).map(String::as_str);
        if !matches!(get("scope"), Some("prose" | "commits" | "ui" | "config" | "code")) {
            problems.push(format!("{rid}: scope must be prose, commits, ui, config or code"));
        }
        let checker = get("checker").unwrap_or("none");
        match get("layer") {
            Some(layer) if LAYERS.contains(&layer) => {
                if checker == "none" && layer != "guidance" {
                    problems.push(format!("{rid}: a rule without a checker is guidance"));
                } else if checker.starts_with("guard.py") && !matches!(layer, "pre-action" | "post-action") {
                    problems.push(format!("{rid}: guard.py rules are pre-action or post-action"));
                } else if checker.starts_with("check.py") && layer != "merge" {
                    problems.push(format!("{rid}: check.py rules are merge"));
                }
            }
            _ => problems.push(format!("{rid}: layer must be one of {}", py_list(&sorted_layers))),
        }
        if !matches!(get("enforcement"), Some("gate" | "advisory")) {
            problems.push(format!("{rid}: enforcement must be gate or advisory"));
        }
        if checker == "none" {
            if get("enforcement") == Some("gate") {
                problems.push(format!("{rid}: gate rule has no checker"));
            }
            continue;
        }
        let Some(cid) = py::split_words(checker).last().copied() else {
            return Err(Stop::Crash("IndexError: list index out of range".into()));
        };
        if !known.contains(cid) {
            problems.push(format!("{rid}: checker {} does not exist", py::repr(checker)));
        }
        if let Some(owner) = used.get(cid) {
            problems.push(format!("{rid}: checker {cid} already enforces {owner}"));
        }
        used.insert(cid.to_string(), rid.to_string());
    }
    for cid in known {
        if !used.contains_key(cid) {
            problems.push(format!("checker {cid} has no rule in the registry"));
        }
    }
    Ok(problems)
}

pub fn known_checkers() -> BTreeSet<String> {
    CHECKERS.iter().chain(GUARDS.iter()).map(|s| s.to_string()).collect()
}

/// `set_gates` collects the checker ids of the registry rules whose enforcement is gate.
pub fn gate_checkers(registry: &Path) -> Result<HashSet<String>> {
    let mut gates = HashSet::new();
    for rule in load_registry(registry)? {
        let checker = rule.get("checker").map(String::as_str).unwrap_or("none");
        if rule.get("enforcement").map(String::as_str) == Some("gate") && checker != "none" {
            match py::split_words(checker).last() {
                Some(cid) => gates.insert(cid.to_string()),
                None => return Err(Stop::Crash("IndexError: list index out of range".into())),
            };
        }
    }
    Ok(gates)
}

pub fn cmd_rules(registry: &Path, out: &mut Vec<String>) -> Result<()> {
    let rules = load_registry(registry)?;
    let problems = registry_problems(&rules, &known_checkers())?;
    for problem in &problems {
        out.push(format!("REGISTRY {problem}"));
    }
    if !problems.is_empty() {
        return Err(Stop::Code(1));
    }
    out.push(format!(
        "registry: {} rules, every gate rule has a checker",
        rules.len()
    ));
    Ok(())
}

pub fn git(repo: &str, argv: &[&str]) -> Result<String> {
    let out = Command::new("git")
        .arg("-C")
        .arg(repo)
        .args(argv)
        .output()
        .map_err(|e| Stop::Usage(format!("error: git: {e}")))?;
    if !out.status.success() {
        return Err(Stop::Usage(format!(
            "error: git {}: {}",
            argv.join(" "),
            py::strip(&py::decode(&out.stderr))
        )));
    }
    Ok(py::universal_newlines(&py::decode(&out.stdout)))
}

pub fn changed_files(repo: &str, base: &str, head: &str) -> Result<Vec<String>> {
    let range = format!("{base}...{head}");
    let text = git(repo, &["diff", "--name-only", "--diff-filter=ACMR", "-z", &range])?;
    Ok(text.split('\0').filter(|n| !n.is_empty()).map(str::to_string).collect())
}

/// `git_show` returns the file content at a revision, or an empty string when the revision lacks the file.
pub fn git_show(repo: &str, rev: &str, name: &str) -> String {
    let spec = format!("{rev}:{name}");
    match Command::new("git").arg("-C").arg(repo).args(["show", &spec]).output() {
        Ok(out) if out.status.success() => py::universal_newlines(&py::decode(&out.stdout)),
        _ => String::new(),
    }
}

static FRONT_MATTER: LazyLock<Re> = LazyLock::new(|| Re::new(r"\A---\r?\n(.*?)\r?\n---\r?\n", DOTALL));
static FRONT_PAIR: LazyLock<Re> = LazyLock::new(|| Re::new(r"^([A-Za-z][\w-]*):\s*(.*?)\s*$", 0));

/// `front_matter` returns the top-level key and value pairs of a leading YAML block.
fn front_matter(text: &str) -> HashMap<String, String> {
    let mut data = HashMap::new();
    if let Some(caps) = FRONT_MATTER.captures(text) {
        for line in py::splitlines(caps.text(1).unwrap()) {
            if let Some(kv) = FRONT_PAIR.captures(line) {
                data.insert(
                    kv.text(1).unwrap().to_string(),
                    py::strip_chars(kv.text(2).unwrap(), "\"'").to_string(),
                );
            }
        }
    }
    data
}

fn blank(text: &str) -> String {
    text.chars().map(|c| if c == '\n' { '\n' } else { ' ' }).collect()
}

static MASK_FENCE: LazyLock<Re> = LazyLock::new(|| Re::new(r"^(\s*)(```|~~~).*?^\s*\2[^\n]*$", MULTILINE | DOTALL));
static MASK_COMMENT: LazyLock<Re> = LazyLock::new(|| Re::new(r"<!--.*?-->", DOTALL));
static MASK_SPAN: LazyLock<Re> = LazyLock::new(|| Re::new(r"(`+)[^`\n]+?\1", 0));
static MASK_QUOTE: LazyLock<Re> = LazyLock::new(|| Re::new(r"^\s*>.*$", MULTILINE));

/// `mask_prose` blanks code fences, inline code, block quotes and HTML comments, and keeps the line numbers.
pub fn mask_prose(text: &str) -> String {
    let text = MASK_FENCE.replace_all(text, blank);
    let text = MASK_COMMENT.replace_all(&text, blank);
    let text = MASK_SPAN.replace_all(&text, blank);
    MASK_QUOTE.replace_all(&text, blank)
}

static OPENER_RE: LazyLock<Re> = LazyLock::new(|| {
    let alternatives: Vec<String> = BANNED_OPENERS
        .iter()
        .map(|o| crate::pyre::escape(o).replace('\'', "['’]"))
        .collect();
    Re::new(
        &format!(
            r"(?:^|[.!?:]\s+|^\s*(?:[-*+]|\d+[.)]|#+)\s+|\|\s*|\*\*)(?:\*\*)?({})\b",
            alternatives.join("|")
        ),
        IGNORECASE,
    )
});
static PLACEHOLDER_CELL: LazyLock<Re> = LazyLock::new(|| Re::new(r"\|\s*[—–]\s*(?=\|)", 0));
static EN_DASH: LazyLock<Re> = LazyLock::new(|| Re::new(r"\s–\s|^–\s", 0));
static GENERATED: LazyLock<Re> = LazyLock::new(|| {
    Re::new(
        r"this file is (auto-?)?generated|<!--\s*generated (from|by)\b|\bdo not hand-edit\b",
        IGNORECASE,
    )
});
static COMMENT_LINE: LazyLock<Re> = LazyLock::new(|| Re::new(r"^\s*(?:#(?!!)|//|/\*|\*|--|;)", 0));

/// `exempt_reason` names the reason that the checks skip a text. Vendored text stays as written, and
/// the checks run on generated files at their source.
pub fn exempt_reason(text: &str) -> &'static str {
    if front_matter(text).get("origin").map(String::as_str) == Some("third-party") {
        return "third-party";
    }
    if GENERATED.is_match(py::head_chars(text, 800)) {
        "generated"
    } else {
        ""
    }
}

/// `hard_line_findings` applies the dash and opener rules to one masked line.
pub fn hard_line_findings(path: &str, scan: &str, number: usize) -> Vec<Finding> {
    let mut findings = Vec::new();
    if scan.contains('—') {
        findings.push(Finding::new(
            "prose.em-dash",
            path,
            "em dash: use a comma, a colon or two sentences",
            number,
        ));
    }
    if EN_DASH.is_match(scan) {
        findings.push(Finding::new(
            "prose.en-dash-separator",
            path,
            "en dash used as a separator",
            number,
        ));
    }
    for caps in OPENER_RE.captures_iter(scan) {
        findings.push(Finding::new(
            "prose.banned-opener",
            path,
            format!("banned opener {}", py::repr(caps.text(1).unwrap())),
            number,
        ));
    }
    findings
}

/// Addendum A shape checkers that prose-skip.txt switches off for a listed path.
const SHAPE_CHECKERS: &[&str] = &[
    "prose.spaced-dash",
    "prose.x-not-y",
    "prose.inline-list-colon",
    "prose.back-reference",
    "prose.quantifier",
    "prose.opening-article",
    "prose.aphorism",
    "prose.precision",
    "prose.sequence-word",
];
const PROSE_SKIP_ENV: &str = "CI_ENFORCEMENT_PROSE_SKIP";

/// `prose_skip_patterns` reads prose-skip.txt from the path in the environment variable, else from the folder
/// of the executable, as the Python checker reads it next to check.py.
pub fn prose_skip_patterns() -> Vec<String> {
    let path = match std::env::var(PROSE_SKIP_ENV).ok().filter(|v| !v.is_empty()) {
        Some(p) => std::path::PathBuf::from(p),
        None => match std::env::current_exe().ok().and_then(|e| e.parent().map(|d| d.join("prose-skip.txt"))) {
            Some(p) => p,
            None => return Vec::new(),
        },
    };
    let Ok(text) = std::fs::read_to_string(&path) else {
        return Vec::new();
    };
    py::splitlines(&text)
        .into_iter()
        .map(|l| py::strip(l).to_string())
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .collect()
}

fn drop_shapes(path: &str, findings: Vec<Finding>) -> Vec<Finding> {
    let patterns = prose_skip_patterns();
    if !patterns.iter().any(|p| py::fnmatch(path, p) || py::fnmatch(path, &format!("*/{p}"))) {
        return findings;
    }
    findings.into_iter().filter(|f| !SHAPE_CHECKERS.contains(&f.checker.as_str())).collect()
}

pub fn prose_findings(path: &str, text: &str) -> Vec<Finding> {
    drop_shapes(path, raw_prose_findings(path, text))
}

fn raw_prose_findings(path: &str, text: &str) -> Vec<Finding> {
    if !exempt_reason(text).is_empty() {
        return Vec::new();
    }
    let mut findings = Vec::new();
    let masked = mask_prose(text);
    for (index, line) in py::splitlines(&masked).into_iter().enumerate() {
        let scan = if py::lstrip(line).starts_with('|') {
            PLACEHOLDER_CELL.replace_all(line, |_| "| ".to_string())
        } else {
            line.to_string()
        };
        findings.extend(hard_line_findings(path, &scan, index + 1));
    }
    findings.extend(phrase_findings(path, text));
    for (number, checker, message) in addendum_a::scan(&masked, text) {
        findings.push(Finding::new(checker, path, message, number));
    }
    findings
}

/// `phrase_findings` runs the banned phrase scanner and the draft scanner on the raw text.
pub fn phrase_findings(path: &str, text: &str) -> Vec<Finding> {
    let mut findings = Vec::new();
    for v in banned::scan_for_violations(text) {
        let checker = if v.severity == "hard" {
            "prose.banned-phrase"
        } else {
            "prose.ai-tell"
        };
        let hint = match v.suggestion {
            Some(s) if !s.is_empty() => format!(" ({s})"),
            _ => String::new(),
        };
        findings.push(Finding::new(
            checker,
            path,
            format!("{}: {}{hint}", v.category, py::repr(&v.phrase)),
            v.line_number,
        ));
    }
    for f in draft::scan(text) {
        findings.push(Finding::new(
            "prose.ai-tell",
            path,
            format!("{}: {}", f.category, py::repr(&f.matched)),
            f.line,
        ));
    }
    findings
}

/// `comment_findings` applies the dash and opener rules to the comment lines of a code file.
pub fn comment_findings(path: &str, text: &str) -> Vec<Finding> {
    if !exempt_reason(text).is_empty() {
        return Vec::new();
    }
    let mut findings = Vec::new();
    for (index, line) in py::splitlines(text).into_iter().enumerate() {
        if COMMENT_LINE.is_match(line) {
            findings.extend(hard_line_findings(path, line, index + 1));
        }
    }
    findings
}

/// `string_findings` applies the hard rules and Addendum A to the user-facing strings of locale files and templates.
pub fn string_findings(path: &str, text: &str) -> Vec<Finding> {
    drop_shapes(path, raw_string_findings(path, text))
}

fn raw_string_findings(path: &str, text: &str) -> Vec<Finding> {
    if !ui_strings::applies(path) || !exempt_reason(text).is_empty() {
        return Vec::new();
    }
    let mut findings = Vec::new();
    let source: Vec<&str> = py::splitlines(text);
    for (number, string) in ui_strings::extract(path, text) {
        findings.extend(hard_line_findings(path, &string, number));
        let raw: &str = if number >= 1 && number <= source.len() { source[number - 1] } else { &string };
        for (checker, message) in addendum_a::scan_line(&string, raw) {
            findings.push(Finding::new(checker, path, message, number));
        }
    }
    findings
}

pub fn scan_any(path: &str, text: &str) -> Vec<Finding> {
    let suffix = py::suffix_lower(path);
    if PROSE_SUFFIXES.contains(&suffix.as_str()) {
        return prose_findings(path, text);
    }
    let mut findings = if CODE_SUFFIXES.contains(&suffix.as_str()) {
        comment_findings(path, text)
    } else {
        Vec::new()
    };
    findings.extend(string_findings(path, text));
    findings
}

pub fn excluded(path: &str, patterns: &[String]) -> bool {
    patterns.iter().any(|p| py::fnmatch(path, p))
}

/// `scannable` skips generated and vendored folders at edit time and keeps the .claude folder in scope.
pub fn scannable(path: &str) -> bool {
    let suffix = py::suffix_lower(path);
    let edit_excludes: Vec<String> = DEFAULT_EXCLUDES
        .iter()
        .filter(|p| !p.contains(".claude") && !p.contains("CHANGELOG"))
        .map(|p| p.to_string())
        .collect();
    !excluded(path, &edit_excludes)
        && (PROSE_SUFFIXES.contains(&suffix.as_str())
            || CODE_SUFFIXES.contains(&suffix.as_str())
            || ui_strings::applies(path))
}

type Key = (String, String, String);

/// `added_findings` returns the edit-gate findings in `after` that `before` lacked.
pub fn added_findings(path: &str, before: &str, after: &str, markers: bool) -> Vec<Finding> {
    if !scannable(path) {
        return Vec::new();
    }
    let keyed = |text: &str| -> Vec<(Key, Finding)> {
        let lines = py::splitlines(text);
        scan_any(path, text)
            .into_iter()
            .filter(|f| EDIT_GATES.contains(&f.checker.as_str()))
            .map(|f| {
                let line = if f.line > 0 && f.line <= lines.len() {
                    py::strip(lines[f.line - 1]).to_string()
                } else {
                    String::new()
                };
                ((f.checker.clone(), f.message.clone(), line), f)
            })
            .collect()
    };
    let mut known: HashMap<Key, usize> = HashMap::new();
    for (key, _) in keyed(before) {
        *known.entry(key).or_insert(0) += 1;
    }
    let mut added = Vec::new();
    for (key, finding) in keyed(after) {
        match known.get_mut(&key) {
            Some(count) if *count > 0 => *count -= 1,
            _ => added.push(finding),
        }
    }
    let reason = exempt_reason(after);
    let suffix = py::suffix_lower(path);
    if markers
        && !reason.is_empty()
        && exempt_reason(before).is_empty()
        && (PROSE_SUFFIXES.contains(&suffix.as_str()) || suffix == ".json")
    {
        added.push(Finding::new(
            "prose.exemption-marker",
            path,
            format!("{reason} marker added: the exemption skips the prose checks, so the leader decides"),
            1,
        ));
    }
    added
}

pub struct ProseArgs {
    pub repo: String,
    pub base: Option<String>,
    pub head: String,
    pub exclude: Vec<String>,
    pub added_only: bool,
    pub paths: Vec<String>,
}

fn read_text(path: &Path) -> Result<String> {
    let bytes = std::fs::read(path).map_err(|e| Stop::Crash(format!("{}: {e}", path.display())))?;
    Ok(py::universal_newlines(&py::decode(&bytes)))
}

pub fn cmd_prose(args: &ProseArgs) -> Result<Vec<Finding>> {
    let repo = Path::new(&args.repo);
    let names: Vec<String> = if !args.paths.is_empty() {
        args.paths.clone()
    } else if let Some(base) = &args.base {
        changed_files(&args.repo, base, &args.head)?
    } else {
        return Err(Stop::Usage("error: give PATHs or --base and --head".into()));
    };
    let mut patterns: Vec<String> = DEFAULT_EXCLUDES.iter().map(|s| s.to_string()).collect();
    patterns.extend(args.exclude.iter().cloned());
    let root = match (&args.base, args.added_only) {
        (Some(base), true) => py::strip(&git(&args.repo, &["merge-base", base, &args.head])?).to_string(),
        (None, true) => "HEAD".to_string(),
        _ => String::new(),
    };
    let mut findings = Vec::new();
    for name in &names {
        let path: PathBuf = if Path::new(name).is_absolute() {
            PathBuf::from(name)
        } else {
            repo.join(name)
        };
        if !path.is_file() || excluded(name, &patterns) {
            continue;
        }
        let text = read_text(&path)?;
        if args.added_only {
            let before = if root.is_empty() {
                String::new()
            } else {
                git_show(&args.repo, &root, name)
            };
            findings.extend(added_findings(name, &before, &text, true));
        } else if PROSE_SUFFIXES.contains(&py::suffix_lower(name).as_str()) {
            findings.extend(prose_findings(name, &text));
        }
    }
    Ok(findings)
}

pub struct TextArgs {
    pub paths: Vec<String>,
    pub event: Option<String>,
}

/// `cmd_text` scans raw text as prose. The text can be a commit message, a PR title and body, or a reply.
/// The path `-` reads stdin.
pub fn cmd_text(args: &TextArgs, stdin: &mut dyn FnMut() -> String) -> Result<Vec<Finding>> {
    let mut findings = Vec::new();
    for name in &args.paths {
        if name == "-" {
            findings.extend(prose_findings("stdin.md", &stdin()));
        } else {
            findings.extend(prose_findings(name, &read_text(Path::new(name))?));
        }
    }
    let env_event = std::env::var("GITHUB_EVENT_PATH").ok().filter(|v| !v.is_empty());
    let event = args.event.clone().or(env_event);
    if args.event.is_some() || args.paths.is_empty() {
        let pull = match &event {
            Some(path) => {
                let text = read_text(Path::new(path))?;
                let value: serde_json::Value =
                    serde_json::from_str(&text).map_err(|e| Stop::Crash(format!("JSONDecodeError: {e}")))?;
                value
                    .get("pull_request")
                    .cloned()
                    .filter(|v| !v.is_null() && v != &serde_json::json!({}))
            }
            None => None,
        };
        for label in ["title", "body"] {
            let text = pull
                .as_ref()
                .and_then(|p| p.get(label))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            findings.extend(prose_findings(&format!("pull-request-{label}"), text));
        }
    }
    Ok(findings)
}

/// `report` prints the findings and returns the exit code.
pub fn report(
    findings: &[Finding],
    gates: &HashSet<String>,
    format: &str,
    advisory_cap: usize,
    out: &mut Vec<String>,
) -> i32 {
    let is_gate = |f: &Finding| gates.contains(&f.checker);
    let gate_findings: Vec<&Finding> = findings.iter().filter(|f| is_gate(f)).collect();
    let advisories: Vec<&Finding> = findings.iter().filter(|f| !is_gate(f)).collect();
    for f in &gate_findings {
        let loc = if f.line > 0 {
            format!("{}:{}", f.where_, f.line)
        } else {
            f.where_.clone()
        };
        if format == "github" {
            let pos = if f.line > 0 {
                format!("file={},line={},", f.where_, f.line)
            } else {
                String::new()
            };
            out.push(format!("::error {pos}title={}::{}", f.checker, f.message));
        }
        out.push(format!("GATE {} {loc} {}", f.checker, f.message));
    }
    let mut shown: HashMap<&str, usize> = HashMap::new();
    for f in &advisories {
        let count = shown.entry(f.where_.as_str()).or_insert(0);
        *count += 1;
        if *count <= advisory_cap {
            let loc = if f.line > 0 {
                format!("{}:{}", f.where_, f.line)
            } else {
                f.where_.clone()
            };
            out.push(format!("ADVISORY {} {loc} {}", f.checker, f.message));
        }
    }
    let displayed: usize = shown.values().map(|n| (*n).min(advisory_cap)).sum();
    let hidden = advisories.len() as isize - displayed as isize;
    if hidden > 0 {
        out.push(format!(
            "ADVISORY ({hidden} more not shown; raise --advisory-cap to list them)"
        ));
    }
    out.push(format!(
        "summary: {} gate finding(s), {} advisory finding(s)",
        gate_findings.len(),
        advisories.len()
    ));
    if gate_findings.is_empty() {
        0
    } else {
        1
    }
}
