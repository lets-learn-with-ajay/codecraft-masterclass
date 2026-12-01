//! Modern Rust Systems - Episode 31: Automated Testing
//! Unit Tests, Integration Tests & Documentation Tests

use ep31_automated_testing::TransactionalStore;

fn main() {
    println!("🦀 Modern Rust Systems - Episode 31: Automated Testing");
    println!("{}", "=".repeat(60));

    let mut store = TransactionalStore::new(50);
    store.set("cluster_region", "us-east-1").expect("Valid set");
    store.set("active_nodes", "16").expect("Valid set");

    println!("Initialized Store: {} entries", store.len());
    println!("  cluster_region: {:?}", store.get("cluster_region"));
    println!("  active_nodes:   {:?}", store.get("active_nodes"));

    println!("\nBeginning atomic transaction...");
    store.begin_transaction().expect("Transaction begin");
    store.set("active_nodes", "24").expect("Stage write");
    store.set("scaling_status", "in_progress").expect("Stage write");

    println!("Staged view inside transaction:");
    println!("  active_nodes:   {:?} (staged update)", store.get("active_nodes"));
    println!("  scaling_status: {:?}", store.get("scaling_status"));

    let committed = store.commit().expect("Transaction commit");
    println!("\nSuccessfully committed {} staged mutations!", committed);
    println!("Committed state: {} total entries", store.len());
    println!("  active_nodes: {:?}", store.get("active_nodes"));

    println!("\nRun the full testing testbed with:");
    println!("  cargo test                # Runs unit, integration, and doc tests");
    println!("  cargo test --doc          # Runs only doc tests");
    println!("  cargo test --test integration_test # Runs integration test suite");
    println!("{}", "=".repeat(60));
}
