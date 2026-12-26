//! Rust Systems Masterclass - Episode 35: Intermediate Capstone (Mini-Ripgrep)
//! Multi-Threaded, Regex-Powered Recursive File Search Engine using Clap,
//! WalkDir, Rayon Parallelism, Binary-File Sniffing & BufReader Line Streaming.

use clap::Parser;
use rayon::prelude::*;
use regex::{Regex, RegexBuilder};
use std::fs::File;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use walkdir::WalkDir;

// ============================================================================
// Phase 1: Modular CLI Contract & Compiled Regex Engine
// ============================================================================

#[derive(Debug, Parser)]
#[command(
    name = "minirg",
    version = "1.0.0",
    about = "Blazing-fast parallel regex file search engine in Rust (Mini-Ripgrep)"
)]
pub struct SearchArgs {
    /// Regular expression pattern to search for
    pub pattern: String,

    /// Root directory or file to search
    #[arg(default_value = ".")]
    pub path: PathBuf,

    /// Case-insensitive matching
    #[arg(short = 'i', long)]
    pub ignore_case: bool,

    /// Restrict search to files with this extension (e.g. rs, py, md)
    #[arg(short = 'e', long)]
    pub ext: Option<String>,

    /// Maximum directory recursion depth
    #[arg(long)]
    pub max_depth: Option<usize>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SearchMatch {
    pub path: PathBuf,
    pub line_number: usize,
    pub line_text: String,
}

#[derive(Debug, Default)]
pub struct SearchStats {
    pub files_scanned: usize,
    pub binary_skipped: usize,
    pub io_errors: usize,
    pub matches: Vec<SearchMatch>,
}

pub fn compile_regex(pattern: &str, ignore_case: bool) -> Result<Regex, regex::Error> {
    RegexBuilder::new(pattern)
        .case_insensitive(ignore_case)
        .build()
}

// ============================================================================
// Phase 2: Binary-File Sniffer & Zero-Allocation BufReader Line Matcher
// ============================================================================

/// Inspects up to the first 8KB of a file for NUL bytes (ripgrep binary heuristic).
pub fn is_likely_binary(path: &Path) -> std::io::Result<bool> {
    let mut file = File::open(path)?;
    let mut probe = [0u8; 8192];
    let n = file.read(&mut probe)?;
    Ok(probe[..n].contains(&0))
}

/// Streams a single text file line-by-line reusing one String buffer to minimize allocations.
pub fn search_file(path: &Path, re: &Regex) -> std::io::Result<Vec<SearchMatch>> {
    let file = File::open(path)?;
    let mut reader = BufReader::with_capacity(64 * 1024, file);
    let mut line_buf = String::new();
    let mut line_number = 0usize;
    let mut matches = Vec::new();

    loop {
        line_buf.clear();
        let bytes = reader.read_line(&mut line_buf)?;
        if bytes == 0 {
            break;
        }
        line_number += 1;
        let trimmed = line_buf.trim_end_matches(['\r', '\n']);
        if re.is_match(trimmed) {
            matches.push(SearchMatch {
                path: path.to_path_buf(),
                line_number,
                line_text: trimmed.to_string(),
            });
        }
    }

    Ok(matches)
}

// ============================================================================
// Phase 3: Parallel Directory Traversal with WalkDir + Rayon
// ============================================================================

pub fn collect_candidate_files(root: &Path, ext_filter: Option<&str>, max_depth: Option<usize>) -> Vec<PathBuf> {
    let mut walker = WalkDir::new(root).follow_links(false);
    if let Some(depth) = max_depth {
        walker = walker.max_depth(depth);
    }

    walker
        .into_iter()
        .filter_map(Result::ok)
        .filter(|entry| entry.file_type().is_file())
        .map(|entry| entry.into_path())
        .filter(|path| match ext_filter {
            Some(expected) => path
                .extension()
                .and_then(|s| s.to_str())
                .map(|ext| ext.eq_ignore_ascii_case(expected))
                .unwrap_or(false),
            None => true,
        })
        .collect()
}

enum FileOutcome {
    Matched(Vec<SearchMatch>),
    SkippedBinary,
    IoError,
}

pub fn run_parallel_search(args: &SearchArgs) -> Result<SearchStats, regex::Error> {
    let re = compile_regex(&args.pattern, args.ignore_case)?;
    let files = collect_candidate_files(&args.path, args.ext.as_deref(), args.max_depth);

    let outcomes: Vec<FileOutcome> = files
        .par_iter()
        .map(|path| match is_likely_binary(path) {
            Ok(true) => FileOutcome::SkippedBinary,
            Ok(false) => match search_file(path, &re) {
                Ok(hits) => FileOutcome::Matched(hits),
                Err(_) => FileOutcome::IoError,
            },
            Err(_) => FileOutcome::IoError,
        })
        .collect();

    let mut stats = SearchStats::default();
    for outcome in outcomes {
        match outcome {
            FileOutcome::Matched(mut hits) => {
                stats.files_scanned += 1;
                stats.matches.append(&mut hits);
            }
            FileOutcome::SkippedBinary => stats.binary_skipped += 1,
            FileOutcome::IoError => stats.io_errors += 1,
        }
    }

    // Deterministic output order regardless of Rayon worker scheduling
    stats
        .matches
        .sort_by(|a, b| a.path.cmp(&b.path).then(a.line_number.cmp(&b.line_number)));

    Ok(stats)
}

fn main() {
    let args = SearchArgs::parse();
    match run_parallel_search(&args) {
        Ok(stats) => {
            for hit in &stats.matches {
                println!("{}:{}:{}", hit.path.display(), hit.line_number, hit.line_text);
            }
            eprintln!(
                "Scanned {} files ({} matches, {} binaries skipped, {} errors)",
                stats.files_scanned,
                stats.matches.len(),
                stats.binary_skipped,
                stats.io_errors
            );
        }
        Err(err) => {
            eprintln!("Invalid regex pattern: {err}");
            std::process::exit(2);
        }
    }
}

// ============================================================================
// Verification Suite (Parallel Walk, Binary Skip, Case-Insensitive, Ext Filter)
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_workspace(tag: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("clock")
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("minirg_{tag}_{nanos}"));
        fs::create_dir_all(dir.join("nested")).expect("create temp dirs");
        fs::write(
            dir.join("alpha.rs"),
            "fn main() {\n    println!(\"Tokio worker ready\");\n}\n",
        )
        .expect("write alpha.rs");
        fs::write(
            dir.join("nested/beta.md"),
            "# Notes\nUse tokio runtime for async I/O.\n",
        )
        .expect("write beta.md");
        fs::write(
            dir.join("nested/blob.bin"),
            b"tokio\x00\x01\x02binary_payload_should_be_skipped",
        )
        .expect("write blob.bin");
        dir
    }

    #[test]
    fn test_parallel_search_skips_binary_and_finds_text_matches() {
        let dir = make_temp_workspace("par_bin");
        let args = SearchArgs {
            pattern: "tokio".into(),
            path: dir.clone(),
            ignore_case: true,
            ext: None,
            max_depth: None,
        };
        let stats = run_parallel_search(&args).expect("search succeeds");
        assert_eq!(stats.files_scanned, 2);
        assert_eq!(stats.binary_skipped, 1);
        assert_eq!(stats.io_errors, 0);
        assert_eq!(stats.matches.len(), 2);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_extension_filter_restricts_scanned_files() {
        let dir = make_temp_workspace("ext_filter");
        let args = SearchArgs {
            pattern: "tokio".into(),
            path: dir.clone(),
            ignore_case: true,
            ext: Some("rs".into()),
            max_depth: None,
        };
        let stats = run_parallel_search(&args).expect("search succeeds");
        assert_eq!(stats.files_scanned, 1);
        assert_eq!(stats.matches.len(), 1);
        assert_eq!(stats.matches[0].line_number, 2);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_case_sensitive_default_distinguishes_case() {
        let dir = make_temp_workspace("case_sens");
        let args = SearchArgs {
            pattern: "Tokio".into(),
            path: dir.clone(),
            ignore_case: false,
            ext: None,
            max_depth: None,
        };
        let stats = run_parallel_search(&args).expect("search succeeds");
        assert_eq!(stats.matches.len(), 1);
        assert!(stats.matches[0].path.ends_with("alpha.rs"));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_invalid_regex_returns_error_cleanly() {
        let res = compile_regex("[unclosed_group", false);
        assert!(res.is_err());
    }

    #[test]
    fn test_clap_cli_parses_flags_and_defaults() {
        let args = SearchArgs::try_parse_from(["minirg", "-i", "-e", "rs", "fn\\s+main", "./src"])
            .expect("valid CLI invocation");
        assert!(args.ignore_case);
        assert_eq!(args.ext.as_deref(), Some("rs"));
        assert_eq!(args.pattern, "fn\\s+main");
        assert_eq!(args.path, PathBuf::from("./src"));
    }
}
