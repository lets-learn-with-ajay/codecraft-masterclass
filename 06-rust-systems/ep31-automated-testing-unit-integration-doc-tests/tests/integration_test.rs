//! Integration test suite for ep31_automated_testing
//!
//! Integration tests reside in the `tests/` directory and interact with the crate
//! strictly as an external client via `use ep31_automated_testing::*`.

use ep31_automated_testing::{StoreError, TransactionalStore};

#[test]
fn test_integration_multi_stage_transaction_commit() -> Result<(), StoreError> {
    let mut store = TransactionalStore::new(100);

    // Initial baseline state
    store.set("account:A", "5000")?;
    store.set("account:B", "3000")?;

    // Atomic transaction: Transfer 1000 from A to B
    store.begin_transaction()?;
    store.set("account:A", "4000")?;
    store.set("account:B", "4000")?;
    store.set("audit:tx_id", "tx_98765")?;

    // Verify staged view
    assert_eq!(store.get("account:A"), Some("4000"));
    assert_eq!(store.get("account:B"), Some("4000"));
    assert_eq!(store.get("audit:tx_id"), Some("tx_98765"));

    // Commit atomically
    let staged_count = store.commit()?;
    assert_eq!(staged_count, 3);

    // Permanent storage reflects committed mutations
    assert_eq!(store.get("account:A"), Some("4000"));
    assert_eq!(store.get("account:B"), Some("4000"));
    assert_eq!(store.get("audit:tx_id"), Some("tx_98765"));
    assert_eq!(store.len(), 3);

    Ok(())
}

#[test]
fn test_integration_tombstone_staging_and_rollback() -> Result<(), StoreError> {
    let mut store = TransactionalStore::new(10);
    store.set("session:token", "xyz_active")?;

    store.begin_transaction()?;
    store.delete("session:token")?;

    // Staged deletion masks the key
    assert_eq!(store.get("session:token"), None);

    // Abort transaction
    store.rollback()?;

    // Key is safely restored
    assert_eq!(store.get("session:token"), Some("xyz_active"));

    Ok(())
}
