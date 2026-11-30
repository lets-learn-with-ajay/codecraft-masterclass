//! Modern Rust Systems - Episode 30: Cargo Mastery: Multi-Crate Workspaces, Feature Flags & Dependencies
//! Structuring Multi-Crate Workspaces, Workspace Inheritance, Conditional Compilation via Feature Flags, and Dependency Overrides

// ============================================================================
// Phase 1: Workspace Shared Core Domain Model
// ============================================================================

pub mod core_domain {
    /// Workspace-wide configuration shared across all member crates.
    #[derive(Debug, Clone, PartialEq)]
    pub struct WorkspaceConfig {
        pub cluster_name: String,
        pub node_id: u32,
        pub max_packet_size: usize,
    }

    impl WorkspaceConfig {
        pub fn new(cluster_name: impl Into<String>, node_id: u32, max_packet_size: usize) -> Self {
            Self {
                cluster_name: cluster_name.into(),
                node_id,
                max_packet_size,
            }
        }
    }

    /// Service identifier used for inter-crate routing and discovery.
    #[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
    pub enum ServiceIdentifier {
        IngressGateway,
        ComputeNode,
        StorageEngine,
    }

    /// Unified data payload passed across multi-crate workspace boundaries.
    #[derive(Debug, Clone, PartialEq)]
    pub struct DataPayload {
        pub source: ServiceIdentifier,
        pub payload_id: u64,
        pub raw_bytes: Vec<u8>,
    }

    impl DataPayload {
        pub fn new(source: ServiceIdentifier, payload_id: u64, raw_bytes: Vec<u8>) -> Self {
            Self {
                source,
                payload_id,
                raw_bytes,
            }
        }

        pub fn byte_len(&self) -> usize {
            self.raw_bytes.len()
        }
    }
}

// ============================================================================
// Phase 2: Feature Matrix & Conditional Compilation
// ============================================================================

pub mod feature_matrix {
    #[allow(unused_imports)]
    use crate::core_domain::DataPayload;

    /// Compressor implementing zero-cost conditional compilation.
    /// Only compiled when the `compression` feature flag is enabled.
    #[cfg(feature = "compression")]
    pub struct Compressor {
        pub level: u8,
    }

    #[cfg(feature = "compression")]
    impl Compressor {
        pub fn new(level: u8) -> Self {
            Self { level }
        }

        /// Simple run-length / header prefix encoding simulation for zero-dependency portability.
        pub fn compress(&self, payload: &DataPayload) -> Vec<u8> {
            let mut compressed = Vec::with_capacity(payload.raw_bytes.len() + 4);
            compressed.push(0xFA); // Compression header tag
            compressed.push(self.level);
            // Simulate run-length / payload encoding
            for &b in &payload.raw_bytes {
                compressed.push(b ^ 0xAA);
            }
            compressed
        }
    }

    /// Cipher engine implementing optional cryptographic transformation.
    /// Only compiled when the `encryption` feature flag is enabled.
    #[cfg(feature = "encryption")]
    pub struct CipherEngine {
        pub key: u8,
    }

    #[cfg(feature = "encryption")]
    impl CipherEngine {
        pub fn new(key: u8) -> Self {
            Self { key }
        }

        /// Symmetric XOR stream cipher simulation for zero-dependency portability.
        pub fn encrypt(&self, data: &[u8]) -> Vec<u8> {
            data.iter().map(|&b| b ^ self.key).collect()
        }
    }

    /// Telemetry registry for production observability.
    /// Only compiled when the `metrics` feature flag is enabled.
    #[cfg(feature = "metrics")]
    pub struct TelemetryRegistry {
        pub counter: u64,
    }

    #[cfg(feature = "metrics")]
    impl TelemetryRegistry {
        pub fn new() -> Self {
            Self { counter: 0 }
        }

        pub fn record_event(&mut self) {
            self.counter += 1;
        }

        pub fn count(&self) -> u64 {
            self.counter
        }
    }

    /// Runtime feature detector inspecting active build flags.
    pub fn get_active_features() -> Vec<&'static str> {
        let mut features = Vec::new();
        if cfg!(feature = "compression") {
            features.push("compression");
        }
        if cfg!(feature = "encryption") {
            features.push("encryption");
        }
        if cfg!(feature = "metrics") {
            features.push("metrics");
        }
        features
    }
}

// ============================================================================
// Phase 3: Multi-Crate Workspace Orchestrator
// ============================================================================

pub mod workspace_orchestrator {
    use crate::core_domain::{DataPayload, WorkspaceConfig};
    use crate::feature_matrix::get_active_features;

    pub struct PipelineExecutionResult {
        pub processed_bytes: usize,
        pub active_features: Vec<&'static str>,
        pub is_compressed: bool,
        pub is_encrypted: bool,
    }

    pub struct PipelineOrchestrator {
        pub config: WorkspaceConfig,
        #[cfg(feature = "metrics")]
        pub metrics: crate::feature_matrix::TelemetryRegistry,
    }

    impl PipelineOrchestrator {
        pub fn new(config: WorkspaceConfig) -> Self {
            Self {
                config,
                #[cfg(feature = "metrics")]
                metrics: crate::feature_matrix::TelemetryRegistry::new(),
            }
        }

        #[allow(unused_mut, unused_assignments)]
        pub fn process_payload(&mut self, payload: &DataPayload) -> (Vec<u8>, PipelineExecutionResult) {
            #[cfg(feature = "metrics")]
            self.metrics.record_event();

            let mut buffer = payload.raw_bytes.clone();
            let mut is_compressed = false;
            let mut is_encrypted = false;

            #[cfg(feature = "compression")]
            {
                let compressor = crate::feature_matrix::Compressor::new(6);
                buffer = compressor.compress(payload);
                is_compressed = true;
            }

            #[cfg(feature = "encryption")]
            {
                let cipher = crate::feature_matrix::CipherEngine::new(0x5A);
                buffer = cipher.encrypt(&buffer);
                is_encrypted = true;
            }

            let result = PipelineExecutionResult {
                processed_bytes: buffer.len(),
                active_features: get_active_features(),
                is_compressed,
                is_encrypted,
            };

            (buffer, result)
        }
    }
}

// ============================================================================
// Top-Level Executable Demonstration
// ============================================================================

fn main() {
    println!("🦀 Modern Rust Systems - Episode 30: Cargo Multi-Crate Workspaces & Feature Flags");
    println!("--------------------------------------------------------------------------------");

    let config = core_domain::WorkspaceConfig::new("production-cluster-us-east", 101, 65536);
    let payload = core_domain::DataPayload::new(
        core_domain::ServiceIdentifier::IngressGateway,
        9001,
        b"Enterprise Cargo Workspace Message Protocol".to_vec(),
    );

    println!("Cluster: {}", config.cluster_name);
    println!("Node ID: {}", config.node_id);
    println!("Payload size: {} bytes", payload.byte_len());

    let mut orchestrator = workspace_orchestrator::PipelineOrchestrator::new(config);
    let (processed_data, meta) = orchestrator.process_payload(&payload);

    println!("Active features: {:?}", meta.active_features);
    println!("Compressed: {}", meta.is_compressed);
    println!("Encrypted: {}", meta.is_encrypted);
    println!("Processed bytes output: {} bytes", processed_data.len());
    println!("✅ Pipeline execution complete.");
}

// ============================================================================
// Automated Unit & Integration Tests
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;
    use core_domain::{DataPayload, ServiceIdentifier, WorkspaceConfig};

    #[test]
    fn test_workspace_config_and_payload_initialization() {
        let config = WorkspaceConfig::new("edge-node-alpha", 42, 32768);
        assert_eq!(config.cluster_name, "edge-node-alpha");
        assert_eq!(config.node_id, 42);
        assert_eq!(config.max_packet_size, 32768);

        let payload = DataPayload::new(ServiceIdentifier::ComputeNode, 1001, vec![1, 2, 3, 4, 5]);
        assert_eq!(payload.source, ServiceIdentifier::ComputeNode);
        assert_eq!(payload.payload_id, 1001);
        assert_eq!(payload.byte_len(), 5);
    }

    #[test]
    #[allow(unused_variables)]
    fn test_feature_flag_gated_compression() {
        let payload = DataPayload::new(ServiceIdentifier::StorageEngine, 2002, vec![0x10, 0x20, 0x30]);

        #[cfg(feature = "compression")]
        {
            let compressor = feature_matrix::Compressor::new(9);
            let compressed = compressor.compress(&payload);
            assert_eq!(compressed[0], 0xFA);
            assert_eq!(compressed[1], 9);
            assert_eq!(compressed.len(), payload.byte_len() + 2);
        }

        #[cfg(not(feature = "compression"))]
        {
            assert!(!feature_matrix::get_active_features().contains(&"compression"));
        }
    }

    #[test]
    #[allow(unused_variables)]
    fn test_feature_flag_gated_encryption() {
        let raw = vec![0xDE, 0xAD, 0xBE, 0xEF];

        #[cfg(feature = "encryption")]
        {
            let cipher = feature_matrix::CipherEngine::new(0xFF);
            let encrypted = cipher.encrypt(&raw);
            assert_eq!(encrypted.len(), raw.len());
            // Double XOR must return original bytes
            let decrypted = cipher.encrypt(&encrypted);
            assert_eq!(decrypted, raw);
        }

        #[cfg(not(feature = "encryption"))]
        {
            assert!(!feature_matrix::get_active_features().contains(&"encryption"));
        }
    }

    #[test]
    fn test_orchestrator_pipeline_execution() {
        let config = WorkspaceConfig::new("test-cluster", 1, 1024);
        let payload = DataPayload::new(ServiceIdentifier::IngressGateway, 3003, vec![7, 8, 9]);

        let mut orchestrator = workspace_orchestrator::PipelineOrchestrator::new(config);
        let (output, result) = orchestrator.process_payload(&payload);

        assert!(result.processed_bytes > 0);
        assert_eq!(output.len(), result.processed_bytes);

        #[cfg(feature = "metrics")]
        {
            assert_eq!(orchestrator.metrics.count(), 1);
        }
    }
}
