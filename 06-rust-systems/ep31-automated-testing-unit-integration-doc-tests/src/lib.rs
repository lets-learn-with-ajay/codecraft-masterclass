//! Modern Rust Systems - Episode 31: Automated Testing
//! Unit Tests, Integration Tests, Documentation Tests & Error Assertions

use std::collections::HashMap;

/// Custom error types for transactional store operations.
#[derive(Debug, PartialEq, Eq)]
pub enum StoreError {
    EmptyKey,
    KeyTooLong(usize),
    KeyNotFound(String),
    TransactionAlreadyActive,
    NoActiveTransaction,
}

impl std::fmt::Display for StoreError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            StoreError::EmptyKey => write!(f, "Store key cannot be empty"),
            StoreError::KeyTooLong(len) => write!(f, "Key length {} exceeds maximum of 64", len),
            StoreError::KeyNotFound(k) => write!(f, "Key '{}' not found in store", k),
            StoreError::TransactionAlreadyActive => write!(f, "A transaction is already staged"),
            StoreError::NoActiveTransaction => write!(f, "No active transaction to commit or rollback"),
        }
    }
}

impl std::error::Error for StoreError {}

/// Private helper function to validate key constraints.
/// Unit tests have access to this private function, while integration tests cannot call it.
fn validate_key(key: &str) -> Result<(), StoreError> {
    if key.is_empty() {
        return Err(StoreError::EmptyKey);
    }
    if key.len() > 64 {
        return Err(StoreError::KeyTooLong(key.len()));
    }
    Ok(())
}

/// A transactional in-memory key-value cache store.
///
/// Supports atomic transactions with staging, commit, and rollback capabilities.
///
/// # Examples
///
/// ```rust
/// use ep31_automated_testing::TransactionalStore;
///
/// let mut store = TransactionalStore::new(100);
/// store.set("cluster_id", "prod-us-east-1").unwrap();
/// assert_eq!(store.get("cluster_id"), Some("prod-us-east-1"));
/// ```
#[derive(Debug, Clone)]
pub struct TransactionalStore {
    storage: HashMap<String, String>,
    staged: Option<HashMap<String, Option<String>>>,
    max_capacity: usize,
}

impl TransactionalStore {
    /// Creates a new `TransactionalStore` with a specified maximum capacity.
    ///
    /// # Panics
    ///
    /// Panics if `max_capacity` is 0.
    ///
    /// # Examples
    ///
    /// ```rust
    /// use ep31_automated_testing::TransactionalStore;
    ///
    /// let store = TransactionalStore::new(50);
    /// assert_eq!(store.len(), 0);
    /// ```
    pub fn new(max_capacity: usize) -> Self {
        assert!(max_capacity > 0, "Store capacity must be strictly positive");
        Self {
            storage: HashMap::new(),
            staged: None,
            max_capacity,
        }
    }

    /// Returns the number of committed key-value pairs in the store.
    pub fn len(&self) -> usize {
        self.storage.len()
    }

    /// Returns `true` if the store contains no committed keys.
    pub fn is_empty(&self) -> bool {
        self.storage.is_empty()
    }

    /// Retrieves the value associated with `key`.
    /// If an active transaction has staged an update, the staged value is returned.
    pub fn get(&self, key: &str) -> Option<&str> {
        if let Some(ref stage) = self.staged {
            if let Some(staged_val) = stage.get(key) {
                return staged_val.as_deref();
            }
        }
        self.storage.get(key).map(|s| s.as_str())
    }

    /// Sets a key-value pair. If a transaction is active, the change is staged.
    pub fn set(&mut self, key: &str, value: &str) -> Result<(), StoreError> {
        validate_key(key)?;

        if let Some(ref mut stage) = self.staged {
            stage.insert(key.to_string(), Some(value.to_string()));
            return Ok(());
        }

        if self.storage.len() >= self.max_capacity && !self.storage.contains_key(key) {
            panic!("Store capacity limit of {} reached", self.max_capacity);
        }

        self.storage.insert(key.to_string(), value.to_string());
        Ok(())
    }

    /// Deletes a key. If a transaction is active, the tombstone is staged.
    pub fn delete(&mut self, key: &str) -> Result<(), StoreError> {
        validate_key(key)?;

        if let Some(ref mut stage) = self.staged {
            stage.insert(key.to_string(), None);
            return Ok(());
        }

        if self.storage.remove(key).is_none() {
            return Err(StoreError::KeyNotFound(key.to_string()));
        }
        Ok(())
    }

    /// Begins an atomic transaction.
    pub fn begin_transaction(&mut self) -> Result<(), StoreError> {
        if self.staged.is_some() {
            return Err(StoreError::TransactionAlreadyActive);
        }
        self.staged = Some(HashMap::new());
        Ok(())
    }

    /// Commits all staged mutations atomically to permanent storage.
    pub fn commit(&mut self) -> Result<usize, StoreError> {
        let stage = self.staged.take().ok_or(StoreError::NoActiveTransaction)?;
        let count = stage.len();

        for (k, opt_val) in stage {
            match opt_val {
                Some(v) => {
                    self.storage.insert(k, v);
                }
                None => {
                    self.storage.remove(&k);
                }
            }
        }
        Ok(count)
    }

    /// Discards all staged mutations without modifying permanent storage.
    pub fn rollback(&mut self) -> Result<(), StoreError> {
        if self.staged.take().is_none() {
            return Err(StoreError::NoActiveTransaction);
        }
        Ok(())
    }
}

// ============================================================================
// Unit Tests (Module #[cfg(test)])
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_unit_basic_crud_operations() {
        let mut store = TransactionalStore::new(10);
        assert!(store.is_empty());
        assert_eq!(store.len(), 0);

        assert!(store.set("service_name", "auth-gateway").is_ok());
        assert_eq!(store.len(), 1);
        assert_eq!(store.get("service_name"), Some("auth-gateway"));
        assert_eq!(store.get("unknown_key"), None);

        assert!(store.delete("service_name").is_ok());
        assert_eq!(store.len(), 0);
        assert_eq!(store.get("service_name"), None);
    }

    #[test]
    fn test_unit_private_validate_key() {
        // Demonstrates that unit tests can verify internal private helper functions
        assert_eq!(validate_key(""), Err(StoreError::EmptyKey));
        assert_eq!(validate_key("valid_key"), Ok(()));

        let long_key = "a".repeat(65);
        assert_eq!(validate_key(&long_key), Err(StoreError::KeyTooLong(65)));
    }

    #[test]
    #[should_panic(expected = "Store capacity must be strictly positive")]
    fn test_unit_should_panic_on_zero_capacity() {
        let _ = TransactionalStore::new(0);
    }

    #[test]
    #[should_panic(expected = "Store capacity limit of 2 reached")]
    fn test_unit_should_panic_on_capacity_overflow() {
        let mut store = TransactionalStore::new(2);
        store.set("k1", "v1").unwrap();
        store.set("k2", "v2").unwrap();
        let _ = store.set("k3", "v3"); // Exceeds capacity
    }

    #[test]
    fn test_unit_result_returning_test() -> Result<(), StoreError> {
        // Idiomatic Rust test: Returning Result<(), E> allows using ? directly in tests
        let mut store = TransactionalStore::new(5);
        store.set("db_host", "127.0.0.1")?;
        store.set("db_port", "5432")?;

        assert_eq!(store.get("db_host"), Some("127.0.0.1"));
        assert_eq!(store.get("db_port"), Some("5432"));
        Ok(())
    }

    #[test]
    fn test_unit_transaction_isolation_and_rollback() -> Result<(), StoreError> {
        let mut store = TransactionalStore::new(10);
        store.set("balance", "1000")?;

        store.begin_transaction()?;
        store.set("balance", "500")?;
        // Staged value is visible in the transaction view
        assert_eq!(store.get("balance"), Some("500"));

        // Rollback discards staged mutations
        store.rollback()?;
        assert_eq!(store.get("balance"), Some("1000"));
        Ok(())
    }
}
