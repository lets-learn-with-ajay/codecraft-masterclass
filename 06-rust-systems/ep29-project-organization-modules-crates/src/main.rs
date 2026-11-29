//! Modern Rust Systems - Episode 29: Project Organization: Modules, Crates & Visibility
//! Module Trees, Path Navigation (crate::, super::, self::), Visibility Modifiers (pub, pub(crate), pub(super)), and Re-exports

// ============================================================================
// Phase 1: Storage Module with Granular Visibility (pub, pub(crate), pub(super))
// ============================================================================

pub mod storage {
    /// Internal low-level block allocation engine.
    /// Completely private to this module: invisible to outside and even submodules.
    struct RawBlockAllocator {
        allocated_bytes: usize,
    }

    impl RawBlockAllocator {
        fn new() -> Self {
            Self { allocated_bytes: 0 }
        }

        fn allocate(&mut self, size: usize) {
            self.allocated_bytes += size;
        }
    }

    /// Submodule managing write-ahead logging.
    pub mod journal {
        /// Entry in the transaction log.
        #[derive(Debug, Clone, PartialEq)]
        pub struct JournalEntry {
            pub tx_id: u64,
            pub key: String,
            pub value: Vec<u8>,
        }

        /// Transaction log buffer visible only within this crate (pub(crate)).
        /// External users importing this library cannot access this internal log directly.
        pub(crate) struct TransactionLog {
            entries: Vec<JournalEntry>,
        }

        impl TransactionLog {
            pub(crate) fn new() -> Self {
                Self { entries: Vec::new() }
            }

            pub(crate) fn append(&mut self, tx_id: u64, key: String, value: Vec<u8>) {
                self.entries.push(JournalEntry { tx_id, key, value });
            }

            pub(crate) fn count(&self) -> usize {
                self.entries.len()
            }

            #[allow(dead_code)]
            pub(crate) fn get_entry(&self, index: usize) -> Option<&JournalEntry> {
                self.entries.get(index)
            }
        }
    }

    /// Transactional key-value store with public interface and private internals.
    pub struct TransactionalStore {
        allocator: RawBlockAllocator,
        // Accessible across this crate via pub(crate)
        pub(crate) log: journal::TransactionLog,
        data: std::collections::HashMap<String, Vec<u8>>,
    }

    impl TransactionalStore {
        pub fn new() -> Self {
            Self {
                allocator: RawBlockAllocator::new(),
                log: journal::TransactionLog::new(),
                data: std::collections::HashMap::new(),
            }
        }

        pub fn insert(&mut self, tx_id: u64, key: impl Into<String>, val: Vec<u8>) {
            let k = key.into();
            self.allocator.allocate(val.len());
            self.log.append(tx_id, k.clone(), val.clone());
            self.data.insert(k, val);
        }

        pub fn get(&self, key: &str) -> Option<&[u8]> {
            self.data.get(key).map(|v| v.as_slice())
        }

        pub fn memory_used(&self) -> usize {
            self.allocator.allocated_bytes
        }
    }
}

// ============================================================================
// Phase 2: Query Engine Submodules & Re-exports (pub use Facade Pattern)
// ============================================================================

pub mod engine {
    pub mod planner {
        #[derive(Debug, Clone, PartialEq)]
        pub enum PlanType {
            PointLookup(String),
            RangeScan { start: String, end: String },
        }

        pub struct QueryPlanner {
            optimization_level: u8,
        }

        impl QueryPlanner {
            pub fn new(opt_level: u8) -> Self {
                Self {
                    optimization_level: opt_level,
                }
            }

            pub fn create_point_plan(&self, key: &str) -> PlanType {
                PlanType::PointLookup(key.to_string())
            }

            pub fn optimization_level(&self) -> u8 {
                self.optimization_level
            }
        }
    }

    pub mod executor {
        use super::planner::PlanType;
        use crate::storage::TransactionalStore;

        pub struct QueryExecutor;

        impl QueryExecutor {
            pub fn execute<'a>(plan: &PlanType, store: &'a TransactionalStore) -> Option<&'a [u8]> {
                match plan {
                    PlanType::PointLookup(key) => store.get(key),
                    PlanType::RangeScan { .. } => None,
                }
            }
        }
    }

    // Re-export key components so callers can import engine::QueryPlanner directly
    pub use executor::QueryExecutor;
    pub use planner::{PlanType, QueryPlanner};
}

// Re-export primary types at the crate root for an ergonomic public API facade
pub use engine::{PlanType, QueryExecutor, QueryPlanner};
pub use storage::TransactionalStore;

// ============================================================================
// Phase 3: Main Entrypoint & Demonstration
// ============================================================================

fn main() {
    println!("=== Rust Modules & Crates Architecture ===");

    // Using re-exported types from crate root
    let mut store = TransactionalStore::new();
    store.insert(101, "cluster:node:1", b"ONLINE".to_vec());
    store.insert(102, "cluster:node:2", b"REBALANCING".to_vec());

    let planner = QueryPlanner::new(3);
    let plan = planner.create_point_plan("cluster:node:1");

    let result = QueryExecutor::execute(&plan, &store);
    if let Some(bytes) = result {
        println!("Queried value: {}", String::from_utf8_lossy(bytes));
    }
    println!("Internal log entries: {}", store.log.count());
    println!("Memory allocated: {} bytes", store.memory_used());
}

// ============================================================================
// Verification Suite & Unit Tests
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_modular_storage_insert_and_retrieval() {
        let mut store = TransactionalStore::new();
        store.insert(1, "alpha", b"val_1".to_vec());
        store.insert(2, "beta", b"val_2".to_vec());

        assert_eq!(store.get("alpha"), Some(&b"val_1"[..]));
        assert_eq!(store.get("beta"), Some(&b"val_2"[..]));
        assert_eq!(store.get("gamma"), None);
        assert_eq!(store.memory_used(), 10);
    }

    #[test]
    fn test_crate_visibility_internal_journal() {
        let mut store = TransactionalStore::new();
        store.insert(42, "telemetry:temp", b"38.5C".to_vec());

        // store.log is pub(crate), so it is accessible inside this crate test module
        assert_eq!(store.log.count(), 1);
        let entry = store.log.get_entry(0).expect("Entry exists");
        assert_eq!(entry.tx_id, 42);
        assert_eq!(entry.key, "telemetry:temp");
        assert_eq!(entry.value, b"38.5C");
    }

    #[test]
    fn test_reexported_facade_query_execution() {
        let mut store = TransactionalStore::new();
        store.insert(99, "sys:status", b"HEALTHY".to_vec());

        // Using root-level re-exports directly
        let planner = QueryPlanner::new(2);
        let plan = planner.create_point_plan("sys:status");

        let res = QueryExecutor::execute(&plan, &store);
        assert_eq!(res, Some(&b"HEALTHY"[..]));
    }

    #[test]
    fn test_query_planner_plan_type_integrity() {
        let planner = QueryPlanner::new(1);
        assert_eq!(planner.optimization_level(), 1);

        let point_plan = planner.create_point_plan("user:profile:100");
        assert_eq!(
            point_plan,
            PlanType::PointLookup("user:profile:100".to_string())
        );
    }
}
