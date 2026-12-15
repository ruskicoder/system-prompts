//! The module holds the command-line entry point of prose-check. The options and the exit codes
//! follow check.py.
//!
//! Exit code 0 means no gate finding, code 1 means a gate finding and code 2 means a usage error.
//! The global options come before the subcommand, as with check.py.

use clap::{Parser, Subcommand};
use prose_check::check::{self, ProseArgs, Stop, TextArgs};
use std::io::{Read, Write};
use std::path::PathBuf;

#[derive(Parser)]
#[command(
    name = "prose-check",
    about = "Rust port of the ci-enforcement prose checker (rules, prose and text)"
)]
struct Cli {
    /// The registry file. The default is rules.yaml in the folder above the crate.
    #[arg(long)]
    registry: Option<PathBuf>,
    #[arg(long, value_parser = ["text", "github"], default_value = "text")]
    format: String,
    /// The number of advisories shown per file.
    #[arg(long, default_value_t = 10)]
    advisory_cap: usize,
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Check the registry against the checkers.
    Rules,
    /// Check the changed prose files for dashes, banned openers and banned phrases.
    Prose {
        #[arg(long, default_value = ".")]
        repo: String,
        #[arg(long)]
        base: Option<String>,
        #[arg(long, default_value = "HEAD")]
        head: String,
        /// Skip the files that match the glob. The option repeats.
        #[arg(long)]
        exclude: Vec<String>,
        /// Gate the text added since the merge base, with the edit-gate rules.
        #[arg(long)]
        added_only: bool,
        paths: Vec<String>,
    },
    /// Check raw text, such as a commit message, a PR title and body, or a reply.
    Text {
        /// The files to scan as prose. The path `-` reads stdin.
        paths: Vec<String>,
        /// The GitHub event JSON. The default is $GITHUB_EVENT_PATH.
        #[arg(long)]
        event: Option<String>,
    },
    /// The other subcommands of check.py. The Rust port does not cover those subcommands.
    #[command(external_subcommand)]
    Other(Vec<String>),
}

fn default_registry() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("rules.yaml")
}

fn run(cli: Cli, out: &mut Vec<String>) -> Result<i32, Stop> {
    let registry = cli.registry.clone().unwrap_or_else(default_registry);
    if let Command::Other(argv) = &cli.command {
        return Err(Stop::Usage(format!(
            "error: the subcommand {} is not part of the Rust port (rules, prose and text); run check.py",
            argv.first().map(String::as_str).unwrap_or("")
        )));
    }
    let mut gates = check::gate_checkers(&registry)?;
    let added_only = matches!(&cli.command, Command::Prose { added_only: true, .. });
    let is_text = matches!(&cli.command, Command::Text { .. });
    if (is_text && gates.contains("prose.message")) || added_only {
        gates.extend(check::EDIT_GATES.iter().map(|s| s.to_string()));
    }
    let findings = match cli.command {
        Command::Rules => {
            check::cmd_rules(&registry, out)?;
            return Ok(0);
        }
        Command::Prose {
            repo,
            base,
            head,
            exclude,
            added_only,
            paths,
        } => check::cmd_prose(&ProseArgs {
            repo,
            base,
            head,
            exclude,
            added_only,
            paths,
        })?,
        Command::Text { paths, event } => {
            let mut stdin = || {
                let mut bytes = Vec::new();
                let _ = std::io::stdin().read_to_end(&mut bytes);
                prose_check::py::universal_newlines(&prose_check::py::decode(&bytes))
            };
            check::cmd_text(&TextArgs { paths, event }, &mut stdin)?
        }
        Command::Other(_) => unreachable!(),
    };
    Ok(check::report(&findings, &gates, &cli.format, cli.advisory_cap, out))
}

fn main() {
    let cli = Cli::parse();
    let mut out = Vec::new();
    let result = run(cli, &mut out);
    let stdout = std::io::stdout();
    let mut handle = std::io::BufWriter::new(stdout.lock());
    for line in &out {
        if writeln!(handle, "{line}").is_err() {
            break;
        }
    }
    let _ = handle.flush();
    let code = match result {
        Ok(code) => code,
        Err(Stop::Code(code)) => code,
        Err(Stop::Usage(message)) => {
            eprintln!("{message}");
            2
        }
        Err(Stop::Crash(message)) => {
            eprintln!("{message}");
            1
        }
    };
    std::process::exit(code);
}
