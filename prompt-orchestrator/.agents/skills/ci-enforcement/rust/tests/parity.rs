//! The parity test runs the Python checker and the Rust binary on shared fixtures and requires
//! the same output. Python is the source of truth, so a difference fails the test.
//!
//! The cases run `check.py` and `prose-check` with the same arguments, the same working directory,
//! the same standard input and the same environment. The cases compare the exit code and the
//! finding records (kind, checker id, file and line number) first, and the full output text next.
//! The failure message prints the first differing records of both sides.
//!
//! The test needs Python 3.11 or newer on the PATH, or the interpreter that PYTHON names.
//! The fixtures live in ../tests/fixtures/parity. The file long_line.md holds one line of about
//! 10,000 characters with four findings at known distances.

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use prose_check::check;

const RUST: &str = env!("CARGO_BIN_EXE_prose-check");

fn skill_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf()
}

fn fixtures() -> PathBuf {
    skill_dir().join("tests").join("fixtures").join("parity")
}

fn python() -> String {
    std::env::var("PYTHON").unwrap_or_else(|_| "python3".to_string())
}

#[derive(Debug)]
struct Run {
    code: i32,
    stdout: String,
    stderr: String,
    elapsed: Duration,
}

struct Case<'a> {
    name: &'a str,
    args: Vec<String>,
    cwd: PathBuf,
    stdin: Option<String>,
    env: Vec<(String, String)>,
}

impl<'a> Case<'a> {
    fn new(name: &'a str, cwd: &Path, args: &[&str]) -> Case<'a> {
        Case {
            name,
            args: args.iter().map(|a| a.to_string()).collect(),
            cwd: cwd.to_path_buf(),
            stdin: None,
            env: Vec::new(),
        }
    }

    fn stdin(mut self, text: &str) -> Self {
        self.stdin = Some(text.to_string());
        self
    }

    fn env(mut self, key: &str, value: &str) -> Self {
        self.env.push((key.to_string(), value.to_string()));
        self
    }
}

fn execute(mut command: Command, case: &Case) -> Run {
    command
        .args(&case.args)
        .current_dir(&case.cwd)
        .env_remove("GITHUB_EVENT_PATH")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    for (key, value) in &case.env {
        command.env(key, value);
    }
    let started = Instant::now();
    let mut child = command.spawn().expect("the interpreter or the binary starts");
    if let Some(text) = &case.stdin {
        child.stdin.take().unwrap().write_all(text.as_bytes()).unwrap();
    } else {
        drop(child.stdin.take());
    }
    let out = child.wait_with_output().unwrap();
    Run {
        code: out.status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&out.stdout).into_owned(),
        stderr: String::from_utf8_lossy(&out.stderr).into_owned(),
        elapsed: started.elapsed(),
    }
}

/// Runs both implementations. The global options come first, then the subcommand and its options, as check.py requires.
fn both(case: &Case) -> (Run, Run) {
    let registry = skill_dir().join("rules.yaml");
    let registry = registry.to_str().unwrap();
    let mut py = Command::new(python());
    py.arg("-B")
        .arg(skill_dir().join("check.py"))
        .args(["--registry", registry]);
    let mut rs = Command::new(RUST);
    rs.args(["--registry", registry]);
    (execute(py, case), execute(rs, case))
}

/// Returns the kind, the checker id and the location of the finding lines. The location holds the file and the line number.
fn records(stdout: &str) -> Vec<(String, String, String)> {
    stdout
        .lines()
        .filter(|l| l.starts_with("GATE ") || l.starts_with("ADVISORY "))
        .map(|l| {
            let mut parts = l.splitn(4, ' ');
            let kind = parts.next().unwrap_or("").to_string();
            let id = parts.next().unwrap_or("").to_string();
            let loc = parts.next().unwrap_or("").to_string();
            (kind, id, loc)
        })
        .collect()
}

fn first_difference<T: PartialEq + std::fmt::Debug>(py: &[T], rs: &[T]) -> String {
    for i in 0..py.len().max(rs.len()) {
        if py.get(i) != rs.get(i) {
            return format!("record {i}: python {:?}, rust {:?}", py.get(i), rs.get(i));
        }
    }
    String::new()
}

fn assert_parity(case: &Case) -> (Run, Run) {
    let (py, rs) = both(case);
    let name = case.name;
    assert_eq!(
        py.code, rs.code,
        "{name}: exit codes differ\npython stderr: {}\nrust stderr: {}",
        py.stderr, rs.stderr
    );
    let (pr, rr) = (records(&py.stdout), records(&rs.stdout));
    assert!(
        pr == rr,
        "{name}: finding ids or line numbers differ: {}",
        first_difference(&pr, &rr)
    );
    let (pl, rl): (Vec<&str>, Vec<&str>) = (py.stdout.lines().collect(), rs.stdout.lines().collect());
    assert!(pl == rl, "{name}: output text differs: {}", first_difference(&pl, &rl));
    if py.code == 2 {
        assert_eq!(py.stderr, rs.stderr, "{name}: usage messages differ");
    }
    (py, rs)
}

fn scratch(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("prose-parity-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn git(repo: &Path, args: &[&str]) -> String {
    let out = Command::new("git")
        .arg("-C")
        .arg(repo)
        .args([
            "-c",
            "user.name=Parity Test",
            "-c",
            "user.email=parity@example.invalid",
            "-c",
            "commit.gpgsign=false",
        ])
        .args(args)
        .output()
        .expect("git runs");
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

fn copy_tree(from: &Path, to: &Path) {
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.path().is_dir() {
            fs::create_dir_all(&target).unwrap();
            copy_tree(&entry.path(), &target);
        } else {
            fs::copy(entry.path(), &target).unwrap();
        }
    }
}

const PROSE_FIXTURES: &[&str] = &[
    "prose_ids.md",
    "waiver.md",
    "fenced.md",
    "frequency.md",
    "long_line.md",
    "long_line_waiver.md",
    "long_line_nospace.md",
    "third_party.md",
    "generated.md",
    "front_matter.md",
    "crlf.md",
    "unicode_words.md",
];

#[test]
fn rules_on_the_real_registry() {
    let case = Case::new("rules", &scratch("rules"), &["rules"]);
    let (py, _) = assert_parity(&case);
    assert_eq!(py.code, 0);
    assert!(py.stdout.starts_with("registry: "));
}

#[test]
fn rules_report_the_same_problems() {
    let dir = scratch("registry");
    let registry = dir.join("bad.yaml");
    let entry = |id: &str, checker: &str, enforcement: &str, layer: &str| {
        format!(
            "  - id: \"{id}\"\n    rule: \"r\"\n    source: \"s\"\n    checker: \"{checker}\"\n    scope: \"prose\"\n    enforcement: \"{enforcement}\"\n    runs: \"ci\"\n    layer: \"{layer}\"\n"
        )
    };
    let mut text = String::from("# comment line\nrules:\n");
    text += &entry("a.one", "check.py prose.em-dash", "gate", "merge");
    text += &entry("a.one", "check.py prose.em-dash", "gate", "merge");
    text += &entry("a.two", "none", "gate", "guidance");
    text += &entry("a.three", "none", "advisory", "merge");
    text += &entry("a.four", "check.py no.such-checker", "advisory", "merge");
    text += &entry("a.five", "guard.py guard.no-verify", "gate", "merge");
    text += &entry("a.six", "check.py prose.quantifier", "gate", "guidance");
    text += &entry("a.seven", "check.py prose.aphorism", "maybe", "somewhere");
    text += "  - id: \"a.eight\"\n    rule: \"r\"\n";
    fs::write(&registry, text).unwrap();
    let args = ["rules"];
    let mut case = Case::new("rules problems", &dir, &args);
    // The global option comes first, so build the command with an explicit registry.
    let (py, rs) = {
        let mut py = Command::new(python());
        py.arg("-B")
            .arg(skill_dir().join("check.py"))
            .args(["--registry", registry.to_str().unwrap()]);
        let mut rs = Command::new(RUST);
        rs.args(["--registry", registry.to_str().unwrap()]);
        case.args = args.iter().map(|a| a.to_string()).collect();
        (execute(py, &case), execute(rs, &case))
    };
    assert_eq!(py.code, 1);
    assert_eq!(py.code, rs.code);
    assert_eq!(py.stdout, rs.stdout, "REGISTRY problem lines differ");
    assert!(py.stdout.contains("REGISTRY a.one: duplicate id"));
}

#[test]
fn registry_outside_the_subset_ends_with_exit_code_one() {
    let dir = scratch("registry-subset");
    let registry = dir.join("odd.yaml");
    fs::write(&registry, "rules:\n  - id: [not, a, string]\n").unwrap();
    let case = Case::new("odd registry", &dir, &["rules"]);
    let mut py = Command::new(python());
    py.arg("-B")
        .arg(skill_dir().join("check.py"))
        .args(["--registry", registry.to_str().unwrap()]);
    let mut rs = Command::new(RUST);
    rs.args(["--registry", registry.to_str().unwrap()]);
    let (py, rs) = (execute(py, &case), execute(rs, &case));
    assert_eq!((py.code, rs.code), (1, 1), "python: {} rust: {}", py.stderr, rs.stderr);
}

#[test]
fn constants_match_python() {
    let script = r#"
import json, sys
sys.path.insert(0, sys.argv[1])
import check, guard
print(json.dumps({
    "checkers": list(check.CHECKERS), "guards": list(guard.GUARDS), "edit_gates": sorted(check.EDIT_GATES),
    "prose_suffixes": sorted(check.PROSE_SUFFIXES), "code_suffixes": sorted(check.CODE_SUFFIXES),
    "excludes": check.DEFAULT_EXCLUDES, "openers": check.BANNED_OPENERS, "layers": sorted(check.LAYERS),
}))
"#;
    let out = Command::new(python())
        .args(["-B", "-c", script])
        .arg(skill_dir())
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .output()
        .expect("python runs");
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    let data: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    let list = |key: &str| -> Vec<String> {
        data[key]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_string())
            .collect()
    };
    let sorted = |items: &[&str]| -> Vec<String> {
        let mut v: Vec<String> = items.iter().map(|s| s.to_string()).collect();
        v.sort();
        v
    };
    let owned = |items: &[&str]| -> Vec<String> { items.iter().map(|s| s.to_string()).collect() };
    assert_eq!(
        list("checkers"),
        owned(check::CHECKERS),
        "CHECKERS differ from check.py"
    );
    assert_eq!(list("guards"), owned(check::GUARDS), "GUARDS differ from guard.py");
    assert_eq!(list("edit_gates"), sorted(check::EDIT_GATES), "EDIT_GATES differ");
    assert_eq!(list("prose_suffixes"), sorted(check::PROSE_SUFFIXES));
    assert_eq!(list("code_suffixes"), sorted(check::CODE_SUFFIXES));
    assert_eq!(list("excludes"), owned(check::DEFAULT_EXCLUDES));
    assert_eq!(list("openers"), owned(check::BANNED_OPENERS));
    assert_eq!(list("layers"), sorted(check::LAYERS));
}

#[test]
fn banned_phrase_data_is_current() {
    let out = Command::new(python())
        .args(["-B"])
        .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("gen_banned_data.py"))
        .arg("--check")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .output()
        .expect("python runs");
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
}

#[test]
fn prose_fixtures_one_by_one() {
    let dir = fixtures();
    for name in PROSE_FIXTURES {
        let case = Case::new(
            name,
            &scratch("prose-one"),
            &["--advisory-cap", "1000", "prose", "--repo", dir.to_str().unwrap(), name],
        );
        assert_parity(&case);
    }
}

#[test]
fn prose_fixtures_report_the_expected_ids() {
    let dir = fixtures();
    let expect: &[(&str, &[&str])] = &[
        (
            "prose_ids.md",
            &[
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
            ],
        ),
        (
            "long_line.md",
            &[
                "prose.em-dash",
                "prose.banned-opener",
                "prose.quantifier",
                "prose.back-reference",
            ],
        ),
        ("fenced.md", &["prose.em-dash"]),
    ];
    for (name, ids) in expect {
        let case = Case::new(
            name,
            &scratch("prose-ids"),
            &["--advisory-cap", "1000", "prose", "--repo", dir.to_str().unwrap(), name],
        );
        let (py, _) = assert_parity(&case);
        let found: Vec<String> = records(&py.stdout).into_iter().map(|r| r.1).collect();
        for id in *ids {
            assert!(
                found.iter().any(|f| f == id),
                "{name}: python reports no {id}; found {found:?}"
            );
        }
    }
}

#[test]
fn waiver_token_waives_only_the_quantifier() {
    let dir = fixtures();
    let case = Case::new(
        "waiver",
        &scratch("waiver"),
        &[
            "--advisory-cap",
            "1000",
            "prose",
            "--repo",
            dir.to_str().unwrap(),
            "waiver.md",
        ],
    );
    let (py, _) = assert_parity(&case);
    let rows = records(&py.stdout);
    let at = |id: &str, line: usize| rows.iter().any(|r| r.1 == id && r.2 == format!("waiver.md:{line}"));
    assert!(
        at("prose.quantifier", 3),
        "the unwaived quantifier on line 3 is reported"
    );
    assert!(
        !rows
            .iter()
            .any(|r| r.1 == "prose.quantifier" && (r.2 == "waiver.md:5" || r.2 == "waiver.md:7")),
        "waived lines stay clean"
    );
    assert!(
        at("prose.inline-list-colon", 9),
        "the waiver does not cover the colon rule"
    );
    assert!(
        at("prose.opening-article", 13),
        "the waiver does not cover the opening article rule"
    );
}

#[test]
fn prose_skip_file_drops_the_shapes_and_keeps_the_hard_rules() {
    let dir = scratch("prose-skip");
    let text = "Key storage never leaves it \u{2014} on the device. The key never leaves the device.\n";
    for name in ["specs/platform/v1/mockups/a.md", "docs/a.md"] {
        let file = dir.join(name);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(&file, text).unwrap();
    }
    let skip = dir.join("prose-skip.txt");
    fs::write(&skip, "# generated\nspecs/platform/*/mockups/*.md\n").unwrap();
    let case = Case::new(
        "prose-skip",
        &dir,
        &[
            "--advisory-cap",
            "1000",
            "prose",
            "--repo",
            dir.to_str().unwrap(),
            "specs/platform/v1/mockups/a.md",
            "docs/a.md",
        ],
    )
    .env("CI_ENFORCEMENT_PROSE_SKIP", skip.to_str().unwrap());
    let (py, _) = assert_parity(&case);
    let rows = records(&py.stdout);
    let at = |id: &str, file: &str| rows.iter().any(|r| r.1 == id && r.2.starts_with(file));
    assert!(at("prose.em-dash", "specs/platform/v1/mockups/a.md"), "hard rule stays on a listed path");
    assert!(!at("prose.quantifier", "specs/platform/v1/mockups/a.md"), "shape rule drops on a listed path");
    assert!(at("prose.quantifier", "docs/a.md"), "shape rule stays on other paths");
}

#[test]
fn fenced_code_is_exempt() {
    let dir = fixtures();
    let case = Case::new(
        "fenced",
        &scratch("fenced"),
        &["prose", "--repo", dir.to_str().unwrap(), "fenced.md"],
    );
    let (py, _) = assert_parity(&case);
    let gate_lines: Vec<String> = records(&py.stdout)
        .into_iter()
        .filter(|r| r.0 == "GATE")
        .map(|r| r.2)
        .collect();
    assert_eq!(
        gate_lines,
        ["fenced.md:3", "fenced.md:24"],
        "only the text outside fences and spans is checked"
    );
}

#[test]
fn a_frequency_after_every_passes() {
    let dir = fixtures();
    let case = Case::new(
        "frequency",
        &scratch("frequency"),
        &[
            "--advisory-cap",
            "1000",
            "prose",
            "--repo",
            dir.to_str().unwrap(),
            "frequency.md",
        ],
    );
    let (py, _) = assert_parity(&case);
    let quantifier_lines: Vec<String> = records(&py.stdout)
        .into_iter()
        .filter(|r| r.1 == "prose.quantifier")
        .map(|r| r.2)
        .collect();
    assert_eq!(
        quantifier_lines,
        ["frequency.md:11", "frequency.md:13"],
        "every 10 seconds passes, every result fails"
    );
}

#[test]
fn prose_all_fixtures_in_one_run_with_the_default_cap_and_github_format() {
    let dir = fixtures();
    let mut args = vec!["prose", "--repo", dir.to_str().unwrap()];
    args.extend(PROSE_FIXTURES);
    assert_parity(&Case::new("all fixtures", &scratch("all"), &args));
    let mut github = vec![
        "--format",
        "github",
        "--advisory-cap",
        "2",
        "prose",
        "--repo",
        dir.to_str().unwrap(),
    ];
    github.extend(PROSE_FIXTURES);
    // The global options precede the subcommand for the binary and for check.py.
    let case = Case::new("github format", &scratch("github"), &github);
    let (py, _) = assert_parity(&case);
    assert!(py.stdout.contains("::error file="));
    assert!(py.stdout.contains("more not shown"));
}

#[test]
fn excluded_paths_and_extra_excludes() {
    let dir = scratch("exclude");
    for name in [
        "docs/a.md",
        "docs/fixtures/b.md",
        "node_modules/x/c.md",
        "packs/p/skills/d.md",
        "CHANGELOG.md",
        "keep/e.md",
    ] {
        let path = dir.join(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, "The build is green — ship it.\n").unwrap();
    }
    let names = [
        "docs/a.md",
        "docs/fixtures/b.md",
        "node_modules/x/c.md",
        "packs/p/skills/d.md",
        "CHANGELOG.md",
        "keep/e.md",
        "missing.md",
    ];
    let mut args = vec!["prose", "--repo", dir.to_str().unwrap()];
    args.extend(names);
    assert_parity(&Case::new("exclude", &dir, &args));
    let mut args = vec![
        "prose",
        "--repo",
        dir.to_str().unwrap(),
        "--exclude",
        "keep/*",
        "--exclude",
        "docs/[a]*",
    ];
    args.extend(names);
    let (py, _) = assert_parity(&Case::new("extra exclude", &dir, &args));
    assert_eq!(py.code, 0, "the extra globs skip both remaining files");
}

#[test]
fn absolute_paths_and_a_missing_repo_argument_form() {
    let dir = fixtures();
    let absolute = dir.join("prose_ids.md");
    let args = ["prose", absolute.to_str().unwrap()];
    assert_parity(&Case::new("absolute path", &scratch("abs"), &args));
}

#[test]
fn usage_errors_match() {
    let dir = scratch("usage");
    assert_parity(&Case::new(
        "no paths and no base",
        &dir,
        &["prose", "--repo", dir.to_str().unwrap()],
    ));
    git(&dir, &["init", "-q", "-b", "main"]);
    let (py, _) = assert_parity(&Case::new(
        "unknown revision",
        &dir,
        &[
            "prose",
            "--repo",
            dir.to_str().unwrap(),
            "--base",
            "nosuchrev",
            "--head",
            "HEAD",
        ],
    ));
    assert_eq!(py.code, 2);
}

#[test]
fn added_only_on_prose_comments_and_ui_strings() {
    let repo = scratch("added");
    git(&repo, &["init", "-q", "-b", "main"]);
    // The base holds old findings that stay untouched, and files that the head changes.
    fs::create_dir_all(repo.join("docs")).unwrap();
    fs::create_dir_all(repo.join("locales")).unwrap();
    fs::write(
        repo.join("docs/old.md"),
        "# Old\n\nThe old line breaks the rule — and stays.\n\nThe handler is called for every result.\n",
    )
    .unwrap();
    fs::write(
        repo.join("locales/old.json"),
        "{\n  \"a\": \"The old string breaks the rule — and stays.\",\n  \"c\": \"Short.\"\n}\n",
    )
    .unwrap();
    fs::write(repo.join("docs/plain.md"), "# Plain\n\nThe line is clean.\n").unwrap();
    git(&repo, &["add", "-A"]);
    git(&repo, &["commit", "-q", "-m", "base"]);
    let base = git(&repo, &["rev-parse", "HEAD"]);
    // The head adds findings, keeps the old ones, moves one old line and adds the exemption marker.
    copy_tree(&fixtures().join("locales"), &repo.join("locales"));
    fs::create_dir_all(repo.join("ui")).unwrap();
    copy_tree(&fixtures().join("ui"), &repo.join("ui"));
    fs::create_dir_all(repo.join("code")).unwrap();
    copy_tree(&fixtures().join("code"), &repo.join("code"));
    for name in PROSE_FIXTURES {
        fs::copy(fixtures().join(name), repo.join("docs").join(name)).unwrap();
    }
    fs::write(
        repo.join("docs/old.md"),
        "# Old\n\nThe new line breaks the rule — as well.\n\nThe old line breaks the rule — and stays.\n\nThe handler is called for every result.\n\nA new line opens with an article.\n",
    )
    .unwrap();
    fs::write(repo.join("locales/old.json"), "{\n  \"a\": \"The old string breaks the rule — and stays.\",\n  \"b\": \"The new string breaks the rule — too.\",\n  \"c\": \"Short.\"\n}\n").unwrap();
    fs::write(
        repo.join("docs/plain.md"),
        "---\norigin: third-party\n---\n\n# Plain\n\nThe line is clean.\n",
    )
    .unwrap();
    git(&repo, &["add", "-A"]);
    git(&repo, &["commit", "-q", "-m", "head"]);
    let head = git(&repo, &["rev-parse", "HEAD"]);
    let args = [
        "--advisory-cap",
        "1000",
        "prose",
        "--added-only",
        "--repo",
        repo.to_str().unwrap(),
        "--base",
        &base,
        "--head",
        &head,
    ];
    let (py, _) = assert_parity(&Case::new("added only", &scratch("added-cwd"), &args));
    let rows = records(&py.stdout);
    let has = |id: &str, loc: &str| rows.iter().any(|r| r.1 == id && r.2 == loc);
    assert!(has("prose.em-dash", "docs/old.md:3"), "the new line is flagged");
    assert!(
        !rows.iter().any(|r| r.2 == "docs/old.md:5"),
        "the old em dash line stays unflagged"
    );
    assert!(
        has("prose.opening-article", "docs/old.md:9"),
        "the added article opener is flagged"
    );
    assert!(
        has("prose.exemption-marker", "docs/plain.md:1"),
        "the added marker is flagged"
    );
    assert!(
        rows.iter().any(|r| r.2.starts_with("locales/en.json:")),
        "locale strings are scanned"
    );
    assert!(
        rows.iter().any(|r| r.2.starts_with("locales/notes.toml:")),
        "TOML strings are scanned"
    );
    assert!(
        rows.iter().any(|r| r.2.starts_with("ui/page.html:")),
        "template strings are scanned"
    );
    assert!(
        rows.iter().any(|r| r.2.starts_with("code/comments.py:")),
        "comment lines are scanned"
    );
    assert!(
        rows.iter().any(|r| r.2.starts_with("code/comments.rs:")),
        "Rust comment lines are scanned"
    );
    assert!(
        !rows.iter().any(|r| r.2 == "locales/old.json:2"),
        "the old string stays unflagged"
    );
    assert!(rows.iter().all(|r| r.0 == "GATE" || r.0 == "ADVISORY"));
    assert!(
        py.stdout.lines().any(|l| l.starts_with("GATE ")),
        "the added-only mode gates the edit rules"
    );
}

#[test]
fn added_only_with_paths_compares_against_head_and_reads_harness_ui_paths() {
    let repo = scratch("added-head");
    git(&repo, &["init", "-q", "-b", "main"]);
    fs::write(repo.join(".harness.toml"), "ui_paths = [\"src/copy/\"]\n").unwrap();
    fs::write(
        repo.join("tracked.md"),
        "# T\n\nThe tracked line breaks the rule — once.\n",
    )
    .unwrap();
    git(&repo, &["add", "-A"]);
    git(&repo, &["commit", "-q", "-m", "base"]);
    fs::create_dir_all(repo.join("src/copy")).unwrap();
    fs::write(
        repo.join("src/copy/menu.rs"),
        "fn menu() -> &'static str { \"The handler is called for every result.\" }\n",
    )
    .unwrap();
    fs::write(
        repo.join("tracked.md"),
        "# T\n\nThe tracked line breaks the rule — once.\n\nThe second line breaks the rule — twice.\n",
    )
    .unwrap();
    fs::write(
        repo.join("untracked.md"),
        "# U\n\nThe untracked line breaks the rule — here.\n",
    )
    .unwrap();
    let args = [
        "--advisory-cap",
        "1000",
        "prose",
        "--added-only",
        "--repo",
        repo.to_str().unwrap(),
        "tracked.md",
        "untracked.md",
        "src/copy/menu.rs",
    ];
    // The working directory is the repository, so both implementations read .harness.toml.
    let (py, _) = assert_parity(&Case::new("added only against HEAD", &repo, &args));
    let rows = records(&py.stdout);
    assert!(
        !rows.iter().any(|r| r.2 == "tracked.md:3"),
        "the committed line stays unflagged"
    );
    assert!(rows.iter().any(|r| r.2 == "tracked.md:5"));
    assert!(rows.iter().any(|r| r.2 == "untracked.md:3"));
    assert!(
        rows.iter()
            .any(|r| r.1 == "prose.quantifier" && r.2 == "src/copy/menu.rs:1"),
        "ui_paths opens the Rust file"
    );
}

#[test]
fn text_from_files_stdin_and_events() {
    let dir = scratch("text");
    let message = dir.join("message.txt");
    fs::write(
        &message,
        "feat(parser): add the scanner\n\nThe scanner reads the file — then writes the report.\nLet's ship it.\n",
    )
    .unwrap();
    assert_parity(&Case::new("text file", &dir, &["text", message.to_str().unwrap()]));
    let stdin_text = "The build is green — ship it.\r\nThe handler is called for every result.\r\n";
    let (py, _) = assert_parity(&Case::new("text stdin", &dir, &["text", "-"]).stdin(stdin_text));
    assert!(
        py.stdout.contains("stdin.md:1"),
        "stdin findings carry the name stdin.md"
    );
    let event = dir.join("event.json");
    let body = "## Summary\r\n\r\nThe build is green — ship it.\r\n\r\n```\r\nevery — fenced\r\n```\r\nThe handler is called for every result.\r\n";
    fs::write(
        &event,
        serde_json::json!({"pull_request": {"title": "Add the scanner — fast", "body": body}}).to_string(),
    )
    .unwrap();
    let (py, _) = assert_parity(&Case::new(
        "text event",
        &dir,
        &["text", "--event", event.to_str().unwrap()],
    ));
    assert!(py.stdout.contains("pull-request-title:1") && py.stdout.contains("pull-request-body:3"));
    assert_parity(
        &Case::new("text event from the environment", &dir, &["text"])
            .env("GITHUB_EVENT_PATH", event.to_str().unwrap()),
    );
    assert_parity(&Case::new(
        "text file and event",
        &dir,
        &["text", message.to_str().unwrap(), "--event", event.to_str().unwrap()],
    ));
    let empty = dir.join("empty.json");
    fs::write(&empty, "{\"pull_request\": null}").unwrap();
    assert_parity(&Case::new(
        "text event without a pull request",
        &dir,
        &["text", "--event", empty.to_str().unwrap()],
    ));
    assert_parity(&Case::new("text with no input", &dir, &["text"]));
    let (py, _) =
        assert_parity(&Case::new("text github format", &dir, &["--format", "github", "text", "-"]).stdin(stdin_text));
    assert!(py.stdout.contains("::error file=stdin.md,line=1,title=prose.em-dash::"));
}

#[test]
fn a_line_over_2000_characters_finishes_in_seconds() {
    let dir = fixtures();
    for name in ["long_line.md", "long_line_waiver.md", "long_line_nospace.md"] {
        let case = Case::new(
            name,
            &scratch("long"),
            &["prose", "--repo", dir.to_str().unwrap(), name],
        );
        let (py, rs) = assert_parity(&case);
        assert!(
            py.elapsed < Duration::from_secs(10),
            "{name}: python took {:?}",
            py.elapsed
        );
        assert!(
            rs.elapsed < Duration::from_secs(10),
            "{name}: rust took {:?}",
            rs.elapsed
        );
    }
    // The line of 600,000 characters keeps the time linear through the slicing.
    let dir = scratch("huge");
    let sentence = "The worker reads the records from the queue and writes the output to the disk. ";
    let mut line = sentence.repeat(7500);
    line.push_str("The handler is called for every result — always. Let's stop.");
    fs::write(dir.join("huge.md"), format!("# Huge\n\n{line}\n")).unwrap();
    let (py, rs) = assert_parity(&Case::new(
        "huge line",
        &dir,
        &["prose", "--repo", dir.to_str().unwrap(), "huge.md"],
    ));
    assert!(py.elapsed < Duration::from_secs(30), "python took {:?}", py.elapsed);
    assert!(rs.elapsed < Duration::from_secs(30), "rust took {:?}", rs.elapsed);
}

/// The generator is small and deterministic, so a failing document reproduces from the seed.
struct Lcg(u64);

impl Lcg {
    fn next(&mut self) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.0 >> 33
    }
    fn pick<'a>(&mut self, items: &[&'a str]) -> &'a str {
        items[(self.next() as usize) % items.len()]
    }
}

#[test]
fn generated_documents_match() {
    let fragments = [
        "every",
        "Every",
        "any",
        "all",
        "each",
        "always",
        "never",
        "it",
        "It",
        "They",
        "they",
        "them",
        "This is",
        "That means",
        "then",
        "and then",
        "is",
        "not",
        "not only",
        "but also",
        ", not ",
        "isn't",
        "it's",
        "Let's",
        "In order to",
        "robust",
        "comprehensive",
        "synergy",
        "In conclusion",
        "here's the thing:",
        "in today's",
        "delve into the topic",
        "plays a key role",
        "—",
        "–",
        " - ",
        "--",
        ":",
        "; ",
        "(see 2024)",
        "(a long aside with many words inside)",
        "`code span`",
        "```",
        "~~~",
        "> quote",
        "<!-- c -->",
        "**bold**",
        "[link](http://x.y/z)",
        "https://example.com/a",
        "40 percent",
        "12 ms",
        "3 files",
        "abcdef1",
        "every 10 seconds",
        "every other day",
        "prose-allow",
        "(unverified)",
        "A ",
        "An ",
        "The ",
        "a ",
        "worker",
        "result",
        "queue",
        "is a ",
        "is the new ",
        "less is more",
        "1. ",
        "- ",
        "# ",
        "| a | b |",
        "|---|---|",
        "\u{301}",
        "²",
        "½",
        "₂",
        "ı",
        "İ",
        "ſ",
        "\u{212a}",
        "\u{a0}",
        "\u{1f}",
        "\u{c}",
        "\r",
        "\u{2028}",
        "\u{85}",
        "\u{200b}",
        "\u{203f}",
        "😀",
        "漢字",
        "Việt",
        "e\u{301}",
        "ß",
        "\u{200d}",
        "\u{ad}",
    ];
    let separators = [" ", "  ", "\n", "\n\n", ". ", "! ", "? ", ", ", ""];
    let dir = scratch("generated");
    let mut rng = Lcg(20240607);
    let mut names = Vec::new();
    for n in 0..300 {
        let mut doc = String::new();
        for _ in 0..(1 + rng.next() % 25) {
            doc.push_str(rng.pick(&fragments));
            doc.push_str(rng.pick(&separators));
        }
        let name = format!("g{n}.md");
        fs::write(dir.join(&name), doc).unwrap();
        names.push(name);
    }
    let mut args = vec!["--advisory-cap", "100000", "prose", "--repo", dir.to_str().unwrap()];
    args.extend(names.iter().map(String::as_str));
    let (py, _) = assert_parity(&Case::new("generated documents", &dir, &args));
    assert!(py.stdout.lines().count() > 300, "the corpus produces findings");
}
