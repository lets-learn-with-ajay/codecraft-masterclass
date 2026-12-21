//! Rust Systems Masterclass - Episode 33: Building Production CLI Tools
//! Type-Safe Subcommands with Clap Derive, Non-Blocking Indicatif Progress Bars,
//! and TTY/NO_COLOR-Aware ANSI Styling with Colored.

use clap::{Parser, Subcommand, ValueEnum};
use colored::Colorize;
use indicatif::{ProgressBar, ProgressDrawTarget, ProgressStyle};
use std::path::PathBuf;
use std::time::Duration;

// ============================================================================
// Phase 1: Type-Safe Clap Derive Schema (Args, Subcommands & ValueEnums)
// ============================================================================

#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum)]
pub enum OutputFormat {
    /// Human-readable colored terminal table
    Text,
    /// Machine-readable JSON lines for CI pipelines
    Json,
    /// Compact CSV summary
    Csv,
}

#[derive(Debug, Parser)]
#[command(
    name = "forgecli",
    version = "1.0.0",
    about = "Production-grade Rust CLI blueprint using Clap, Indicatif & Colored",
    long_about = None
)]
pub struct Cli {
    /// Increase verbosity (-v, -vv, -vvv)
    #[arg(short, long, action = clap::ArgAction::Count, global = true)]
    pub verbose: u8,

    /// Output format for downstream scripting
    #[arg(short, long, value_enum, default_value_t = OutputFormat::Text, global = true)]
    pub format: OutputFormat,

    /// Disable ANSI color sequences (also respects NO_COLOR env var)
    #[arg(long, env = "NO_COLOR", default_value_t = false, global = true)]
    pub no_color: bool,

    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Debug, Subcommand, PartialEq, Eq)]
pub enum Commands {
    /// Scan a workspace directory for oversized or suspicious artifacts
    Scan {
        /// Target path to inspect
        #[arg(value_name = "PATH", default_value = ".")]
        target: PathBuf,

        /// Maximum concurrent worker threads
        #[arg(short = 'j', long, default_value_t = 4, value_parser = clap::value_parser!(u16).range(1..=64))]
        jobs: u16,

        /// Fail with non-zero exit code if any warning is found
        #[arg(long)]
        strict: bool,
    },

    /// Benchmark and verify streaming batch throughput with a progress bar
    Bench {
        /// Number of simulated work items to process
        #[arg(short, long, default_value_t = 50, value_parser = clap::value_parser!(u64).range(1..=10_000))]
        items: u64,

        /// Simulated latency per item in milliseconds
        #[arg(long, default_value_t = 2)]
        delay_ms: u64,
    },
}

// ============================================================================
// Phase 2: Non-Blocking Indicatif Progress Engine
// ============================================================================

#[derive(Debug, PartialEq, Eq)]
pub struct BatchReport {
    pub processed: u64,
    pub warnings: u64,
    pub exit_code: i32,
}

pub fn build_progress_bar(total: u64, headless: bool) -> ProgressBar {
    let pb = if headless {
        ProgressBar::with_draw_target(Some(total), ProgressDrawTarget::hidden())
    } else {
        ProgressBar::new(total)
    };
    let style = ProgressStyle::with_template(
        "{spinner:.cyan} [{elapsed_precise}] [{bar:32.green/blue}] {pos}/{len} ({eta}) {msg}",
    )
    .expect("valid indicatif progress template")
    .progress_chars("=>-");
    pb.set_style(style);
    pb
}

pub fn run_batch_benchmark(items: u64, delay_ms: u64, headless: bool) -> BatchReport {
    let pb = build_progress_bar(items, headless);
    let mut warnings = 0u64;

    for i in 0..items {
        if i % 17 == 16 {
            warnings += 1;
        }
        pb.set_message(format!("chunk #{i}"));
        pb.inc(1);
        if delay_ms > 0 {
            std::thread::sleep(Duration::from_millis(delay_ms));
        }
    }

    pb.finish_with_message("done");
    BatchReport {
        processed: items,
        warnings,
        exit_code: 0,
    }
}

// ============================================================================
// Phase 3: TTY / NO_COLOR-Aware Output Formatting
// ============================================================================

pub fn format_summary(
    report: &BatchReport,
    format: OutputFormat,
    no_color: bool,
) -> String {
    match format {
        OutputFormat::Json => format!(
            "{{\"processed\":{},\"warnings\":{},\"exit_code\":{}}}",
            report.processed, report.warnings, report.exit_code
        ),
        OutputFormat::Csv => format!(
            "processed,warnings,exit_code\n{},{},{}",
            report.processed, report.warnings, report.exit_code
        ),
        OutputFormat::Text => {
            if no_color {
                format!(
                    "[OK] Processed {} items ({} warnings, exit={})",
                    report.processed, report.warnings, report.exit_code
                )
            } else {
                format!(
                    "{} Processed {} items ({} warnings, exit={})",
                    "[OK]".green().bold(),
                    report.processed.to_string().cyan().bold(),
                    report.warnings.to_string().yellow(),
                    report.exit_code
                )
            }
        }
    }
}

pub fn execute(cli: &Cli, headless: bool) -> (BatchReport, String) {
    colored::control::set_override(!cli.no_color);
    let report = match &cli.command {
        Commands::Scan { target, jobs, strict } => {
            let simulated_warnings = if target.to_string_lossy().contains("warn") {
                2
            } else {
                0
            };
            let exit_code = if *strict && simulated_warnings > 0 { 1 } else { 0 };
            BatchReport {
                processed: u64::from(*jobs) * 10,
                warnings: simulated_warnings,
                exit_code,
            }
        }
        Commands::Bench { items, delay_ms } => run_batch_benchmark(*items, *delay_ms, headless),
    };

    let output = format_summary(&report, cli.format, cli.no_color);
    (report, output)
}

fn main() {
    let cli = Cli::parse();
    let (report, rendered) = execute(&cli, false);
    println!("{rendered}");
    if report.exit_code != 0 {
        std::process::exit(report.exit_code);
    }
}

// ============================================================================
// Verification Suite (Clap try_parse_from, Range Bounds, Progress & Formatting)
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_clap_parse_scan_subcommand_and_global_flags() {
        let cli = Cli::try_parse_from([
            "forgecli",
            "-vv",
            "--format",
            "json",
            "scan",
            "/tmp/workspace",
            "-j",
            "8",
            "--strict",
        ])
        .expect("valid scan invocation");

        assert_eq!(cli.verbose, 2);
        assert_eq!(cli.format, OutputFormat::Json);
        assert_eq!(
            cli.command,
            Commands::Scan {
                target: PathBuf::from("/tmp/workspace"),
                jobs: 8,
                strict: true,
            }
        );
    }

    #[test]
    fn test_clap_rejects_out_of_range_jobs() {
        let err = Cli::try_parse_from(["forgecli", "scan", "-j", "0"]);
        assert!(err.is_err(), "jobs=0 must be rejected by value_parser range 1..=64");

        let err_hi = Cli::try_parse_from(["forgecli", "scan", "-j", "128"]);
        assert!(err_hi.is_err(), "jobs=128 must be rejected by value_parser range 1..=64");
    }

    #[test]
    fn test_strict_scan_returns_nonzero_exit_code_on_warnings() {
        let cli = Cli::try_parse_from(["forgecli", "--no-color", "scan", "warn_dir", "--strict"])
            .expect("valid strict scan");
        let (report, rendered) = execute(&cli, true);
        assert_eq!(report.warnings, 2);
        assert_eq!(report.exit_code, 1);
        assert!(rendered.contains("[OK] Processed 40 items (2 warnings, exit=1)"));
    }

    #[test]
    fn test_headless_indicatif_benchmark_completes() {
        let cli = Cli::try_parse_from(["forgecli", "--format", "json", "bench", "--items", "20", "--delay-ms", "0"])
            .expect("valid bench command");
        let (report, rendered) = execute(&cli, true);
        assert_eq!(report.processed, 20);
        assert_eq!(report.warnings, 1);
        assert_eq!(rendered, "{\"processed\":20,\"warnings\":1,\"exit_code\":0}");
    }

    #[test]
    fn test_csv_and_no_color_formatting() {
        let report = BatchReport {
            processed: 100,
            warnings: 3,
            exit_code: 0,
        };
        assert_eq!(
            format_summary(&report, OutputFormat::Csv, true),
            "processed,warnings,exit_code\n100,3,0"
        );
        let plain = format_summary(&report, OutputFormat::Text, true);
        assert!(!plain.contains("\x1b["), "no_color output must not contain ANSI escapes");
    }
}
