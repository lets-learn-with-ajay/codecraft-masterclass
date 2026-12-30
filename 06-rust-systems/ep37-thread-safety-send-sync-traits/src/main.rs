//! Rust Systems Masterclass - Episode 37: Thread Safety Guarantees (Send & Sync)
//! Compile-Time Auto-Trait Bounds, Static Send/Sync Proof Gates, PhantomData Opt-Outs,
//! and Safe Multi-Threaded Sharing with Arc, Mutex, RwLock & Atomics.

use std::cell::{Cell, RefCell};
use std::marker::PhantomData;
use std::rc::Rc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::thread;

// ============================================================================
// Phase 1: Zero-Cost Compile-Time Send & Sync Static Assertion Gates
// ============================================================================

/// Zero-runtime-cost compile-time proof that `T` can be moved across threads.
pub const fn assert_send<T: Send>() {}

/// Zero-runtime-cost compile-time proof that `&T` can be shared across threads.
pub const fn assert_sync<T: Sync>() {}

/// Zero-runtime-cost proof that `T` is both Send and Sync.
pub const fn assert_send_sync<T: Send + Sync>() {}

/// Composed domain record: automatically inherits `Send + Sync` because EVERY
/// field (`String`, `u64`, `Vec<i32>`) is `Send + Sync` (auto-trait propagation).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TelemetryRecord {
    pub service: String,
    pub latency_us: u64,
    pub buckets: Vec<i32>,
}

// ============================================================================
// Phase 2: Auto-Trait Poisoning & Safe Opt-Out via PhantomData
// ============================================================================

/// A thread-pinned handle (e.g., an OpenGL context or thread-local arena) that
/// MUST NEVER be sent or shared across OS threads. Adding `PhantomData<Rc<()>>`
/// opts out of BOTH `Send` and `Sync` cleanly with zero runtime bytes & zero `unsafe`.
#[derive(Debug)]
pub struct ThreadPinnedHandle {
    pub local_id: u32,
    _not_send_or_sync: PhantomData<Rc<()>>,
}

impl ThreadPinnedHandle {
    pub fn new(local_id: u32) -> Self {
        Self {
            local_id,
            _not_send_or_sync: PhantomData,
        }
    }
}

/// A single-owner interior-mutable counter that CAN be moved to another thread (`Send`)
/// but CANNOT be shared concurrently via `&T` (`!Sync`), modeled via `Cell<u64>`.
#[derive(Debug)]
pub struct MovableNonSyncCounter {
    count: Cell<u64>,
}

impl MovableNonSyncCounter {
    pub fn new(initial: u64) -> Self {
        Self {
            count: Cell::new(initial),
        }
    }

    pub fn increment(&self) -> u64 {
        let next = self.count.get() + 1;
        self.count.set(next);
        next
    }

    pub fn get(&self) -> u64 {
        self.count.get()
    }
}

// ============================================================================
// Phase 3: Making Non-Sync State Thread-Safe (Arc + Atomic + RwLock)
// ============================================================================

/// Production-grade thread-safe metrics registry:
/// - `AtomicU64` gives lock-free `Send + Sync` hot-path counters.
/// - `RwLock<Vec<String>>` turns interior-mutable collections into `Send + Sync`.
/// - Wrapping in `Arc` allows cheap cloned handles across `'static` OS threads.
#[derive(Debug, Default)]
pub struct SharedMetricsRegistry {
    requests: AtomicU64,
    errors: AtomicU64,
    audit_log: RwLock<Vec<String>>,
}

impl SharedMetricsRegistry {
    pub fn new_shared() -> Arc<Self> {
        Arc::new(Self::default())
    }

    pub fn record_request(&self, failed: bool, note: Option<&str>) {
        self.requests.fetch_add(1, Ordering::Relaxed);
        if failed {
            self.errors.fetch_add(1, Ordering::Relaxed);
        }
        if let Some(msg) = note {
            let mut log = self.audit_log.write().expect("rwlock not poisoned");
            log.push(msg.to_string());
        }
    }

    pub fn snapshot(&self) -> (u64, u64, usize) {
        let reqs = self.requests.load(Ordering::Relaxed);
        let errs = self.errors.load(Ordering::Relaxed);
        let logs = self.audit_log.read().expect("rwlock not poisoned").len();
        (reqs, errs, logs)
    }
}

/// Demonstrates how `Mutex<T>` upgrades ANY `T: Send` (even `!Sync` types like
/// `RefCell<Vec<i32>>`) into `Send + Sync` by enforcing mutually exclusive access.
pub fn parallel_accumulate_via_mutex(workers: usize, per_worker: i32) -> i32 {
    let shared = Arc::new(Mutex::new(RefCell::new(Vec::<i32>::new())));
    let mut handles = Vec::with_capacity(workers);

    for w in 0..workers {
        let cloned = Arc::clone(&shared);
        handles.push(thread::spawn(move || {
            let guard = cloned.lock().expect("mutex not poisoned");
            let mut vec = guard.borrow_mut();
            for i in 1..=per_worker {
                vec.push(i + (w as i32) * 0);
            }
        }));
    }

    for h in handles {
        h.join().expect("worker joined");
    }

    let guard = shared.lock().expect("mutex not poisoned");
    let sum: i32 = guard.borrow().iter().sum();
    sum
}

fn main() {
    assert_send_sync::<TelemetryRecord>();
    assert_send_sync::<SharedMetricsRegistry>();
    assert_send::<MovableNonSyncCounter>();

    let registry = SharedMetricsRegistry::new_shared();
    registry.record_request(false, Some("boot"));
    println!("Snapshot: {:?}", registry.snapshot());
}

// ============================================================================
// Verification Suite (Compile-Time Proofs, Auto-Traits, Multi-Thread Sharing)
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compile_time_send_and_sync_assertions() {
        // Primitive & composed Send + Sync types
        assert_send_sync::<TelemetryRecord>();
        assert_send_sync::<SharedMetricsRegistry>();
        assert_send_sync::<Arc<SharedMetricsRegistry>>();
        assert_send_sync::<Arc<Mutex<RefCell<Vec<i32>>>>>();

        // MovableNonSyncCounter is Send (can cross thread boundary by value)
        assert_send::<MovableNonSyncCounter>();

        // PhantomData<Rc<()>> adds zero runtime size overhead
        assert_eq!(std::mem::size_of::<ThreadPinnedHandle>(), std::mem::size_of::<u32>());
    }

    #[test]
    fn test_send_moves_non_sync_counter_safely_across_threads() {
        let counter = MovableNonSyncCounter::new(10);
        counter.increment();

        // Moving ownership (Send) into a worker thread is 100% data-race-free
        let handle = thread::spawn(move || {
            counter.increment();
            counter.increment();
            counter.get()
        });
        assert_eq!(handle.join().expect("join"), 13);
    }

    #[test]
    fn test_shared_metrics_registry_exact_under_multi_thread_contention() {
        let registry = SharedMetricsRegistry::new_shared();
        let mut handles = Vec::new();

        for w in 0..8 {
            let reg = Arc::clone(&registry);
            handles.push(thread::spawn(move || {
                for i in 0..250 {
                    let is_err = i % 10 == 0;
                    let note = if i == 0 { Some("worker-started") } else { None };
                    reg.record_request(is_err, note);
                }
                let _ = w;
            }));
        }

        for h in handles {
            h.join().expect("worker finished");
        }

        let (reqs, errs, logs) = registry.snapshot();
        assert_eq!(reqs, 8 * 250);
        assert_eq!(errs, 8 * 25);
        assert_eq!(logs, 8);
    }

    #[test]
    fn test_mutex_upgrades_send_non_sync_refcell_to_sync() {
        // 4 workers each push 1..=50 (sum = 1275 per worker -> 5100 total)
        let total = parallel_accumulate_via_mutex(4, 50);
        assert_eq!(total, 4 * (50 * 51 / 2));
    }

    #[test]
    fn test_thread_pinned_handle_operates_on_owning_thread() {
        let handle = ThreadPinnedHandle::new(77);
        assert_eq!(handle.local_id, 77);
    }
}
