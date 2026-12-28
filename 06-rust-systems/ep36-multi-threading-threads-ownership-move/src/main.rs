//! Rust Systems Masterclass - Episode 36: Multi-Threaded Concurrency
//! OS Threads with std::thread::spawn, move Ownership Transfer, thread::Builder,
//! Zero-Clone Scoped Threads (std::thread::scope) & JoinHandle Panic Isolation.

use std::any::Any;
use std::thread::{self, JoinHandle};

// ============================================================================
// Phase 1: Spawning OS Threads with `move` Ownership & JoinHandle Aggregation
// ============================================================================

/// Splits an owned Vec<i64> into `num_workers` chunks, moves ownership of each
/// owned chunk into a native OS thread, and aggregates partial sums via JoinHandle.
pub fn parallel_owned_sum(data: Vec<i64>, num_workers: usize) -> i64 {
    if data.is_empty() {
        return 0;
    }
    let workers = num_workers.max(1).min(data.len());
    let chunk_size = data.len().div_ceil(workers);

    let mut handles: Vec<JoinHandle<i64>> = Vec::with_capacity(workers);
    let mut iter = data.into_iter();

    for worker_id in 0..workers {
        let chunk: Vec<i64> = iter.by_ref().take(chunk_size).collect();
        if chunk.is_empty() {
            break;
        }
        // `move` transfers ownership of `chunk` so the closure satisfies `'static`
        let handle = thread::Builder::new()
            .name(format!("sum-worker-{worker_id}"))
            .spawn(move || chunk.into_iter().sum::<i64>())
            .expect("OS thread spawn succeeded");
        handles.push(handle);
    }

    handles
        .into_iter()
        .map(|h| h.join().expect("sum worker did not panic"))
        .sum()
}

// ============================================================================
// Phase 2: Zero-Clone Stack Borrowing via std::thread::scope (Rust 1.63+)
// ============================================================================

/// Computes max value across a borrowed slice `&[i64]` using scoped OS threads
/// WITHOUT cloning data or wrapping it in Arc, because `thread::scope` guarantees
/// all spawned threads join before the scope exits.
pub fn parallel_scoped_max(slice: &[i64], num_workers: usize) -> Option<i64> {
    if slice.is_empty() {
        return None;
    }
    let workers = num_workers.max(1).min(slice.len());
    let chunk_size = slice.len().div_ceil(workers);

    thread::scope(|s| {
        let mut handles = Vec::with_capacity(workers);
        for chunk in slice.chunks(chunk_size) {
            handles.push(s.spawn(move || chunk.iter().copied().max()));
        }

        handles
            .into_iter()
            .filter_map(|h| h.join().expect("scoped worker joined"))
            .max()
    })
}

// ============================================================================
// Phase 3: Supervisor Panic Isolation & Diagnostic Recovery via JoinHandle
// ============================================================================

#[derive(Debug, PartialEq, Eq)]
pub enum TaskOutcome<T> {
    Completed(T),
    Panicked(String),
}

pub fn extract_panic_message(payload: Box<dyn Any + Send>) -> String {
    if let Some(s) = payload.downcast_ref::<&str>() {
        (*s).to_string()
    } else if let Some(s) = payload.downcast_ref::<String>() {
        s.clone()
    } else {
        "unknown non-string panic payload".to_string()
    }
}

/// Runs heterogeneous worker tasks in parallel OS threads, isolating any worker
/// panic so healthy sibling threads still complete and report their results.
pub fn run_isolated_workers<F, T>(tasks: Vec<(String, F)>) -> Vec<(String, TaskOutcome<T>)>
where
    F: FnOnce() -> T + Send + 'static,
    T: Send + 'static,
{
    let handles: Vec<(String, JoinHandle<T>)> = tasks
        .into_iter()
        .map(|(name, job)| {
            let handle = thread::Builder::new()
                .name(name.clone())
                .spawn(job)
                .expect("spawn isolated worker");
            (name, handle)
        })
        .collect();

    handles
        .into_iter()
        .map(|(name, handle)| match handle.join() {
            Ok(val) => (name, TaskOutcome::Completed(val)),
            Err(payload) => (name, TaskOutcome::Panicked(extract_panic_message(payload))),
        })
        .collect()
}

fn main() {
    let nums: Vec<i64> = (1..=10_000).collect();
    let max_val = parallel_scoped_max(&nums, 4);
    let total = parallel_owned_sum(nums, 4);
    println!("Parallel sum: {total} | Scoped max: {max_val:?}");
}

// ============================================================================
// Verification Suite (Spawn/Move, Named Threads, Scoped Borrow, Panic Recovery)
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parallel_owned_sum_matches_sequential() {
        let nums: Vec<i64> = (1..=1_000).collect();
        let expected: i64 = (1_000 * 1_001) / 2;
        assert_eq!(parallel_owned_sum(nums, 4), expected);
        assert_eq!(parallel_owned_sum(vec![], 4), 0);
    }

    #[test]
    fn test_scoped_threads_borrow_stack_slice_without_cloning() {
        let stack_data = [12, -5, 99, 44, 1024, 7, 333, 88];
        assert_eq!(parallel_scoped_max(&stack_data, 3), Some(1024));
        assert_eq!(parallel_scoped_max(&[], 3), None);
    }

    #[test]
    fn test_thread_builder_propagates_worker_name() {
        let handle = thread::Builder::new()
            .name("metrics-flusher-01".into())
            .spawn(|| thread::current().name().unwrap_or("unnamed").to_string())
            .expect("spawn named thread");
        assert_eq!(handle.join().expect("join"), "metrics-flusher-01");
    }

    #[test]
    fn test_supervisor_isolates_worker_panic_and_preserves_siblings() {
        let tasks: Vec<(String, Box<dyn FnOnce() -> i32 + Send>)> = vec![
            ("healthy-a".into(), Box::new(|| 42)),
            ("faulty-b".into(), Box::new(|| panic!("corrupt frame header"))),
            ("healthy-c".into(), Box::new(|| 99)),
        ];
        let results = run_isolated_workers(tasks);
        assert_eq!(results.len(), 3);
        assert_eq!(results[0], ("healthy-a".into(), TaskOutcome::Completed(42)));
        assert_eq!(
            results[1],
            ("faulty-b".into(), TaskOutcome::Panicked("corrupt frame header".into()))
        );
        assert_eq!(results[2], ("healthy-c".into(), TaskOutcome::Completed(99)));
    }

    #[test]
    fn test_owned_panic_string_payload_extracted() {
        let tasks: Vec<(String, Box<dyn FnOnce() -> () + Send>)> = vec![(
            "dynamic-panic".into(),
            Box::new(|| {
                let code = 503;
                panic!("upstream unavailable: HTTP {code}");
            }),
        )];
        let results = run_isolated_workers(tasks);
        assert_eq!(
            results[0],
            (
                "dynamic-panic".into(),
                TaskOutcome::Panicked("upstream unavailable: HTTP 503".into())
            )
        );
    }
}
