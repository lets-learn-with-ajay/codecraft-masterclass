//! Rust Systems Masterclass - Episode 34: Serialization & Data Pipelines with Serde
//! Zero-Reflection Derive Macros, Secret Redaction, Custom Deserializers,
//! Tagged Enums, TOML Configs & High-Throughput Packed Bincode.

use serde::{Deserialize, Deserializer, Serialize};

// ============================================================================
// Phase 1: Serde Derive Attributes, Secret Redaction & Tagged Enums
// ============================================================================

fn default_timeout_ms() -> u64 {
    2_500
}

fn deserialize_valid_port<'de, D>(deserializer: D) -> Result<u16, D::Error>
where
    D: Deserializer<'de>,
{
    let port = u16::deserialize(deserializer)?;
    if port < 1024 {
        return Err(serde::de::Error::custom(format!(
            "privileged port {port} rejected; expected 1024..=65535"
        )));
    }
    Ok(port)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ServiceConfig {
    pub service_name: String,

    #[serde(deserialize_with = "deserialize_valid_port")]
    pub listen_port: u16,

    #[serde(default = "default_timeout_ms")]
    pub timeout_ms: u64,

    #[serde(skip_serializing_if = "Option::is_none")]
    pub region_hint: Option<String>,

    /// Accepted on deserialize, never leaked in serialized JSON/TOML logs
    #[serde(default, skip_serializing)]
    pub api_secret: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum TelemetryEvent {
    Metric { key: String, value: i64 },
    Alert { severity: u8, message: String },
}

// ============================================================================
// Phase 2: Zero-Copy Deserialization Borrowing Directly From Input Buffer
// ============================================================================

#[derive(Debug, PartialEq, Eq, Deserialize)]
pub struct ZeroCopyLogFrame<'a> {
    pub trace_id: &'a str,
    pub path: &'a str,
    pub status: u16,
}

pub fn parse_zero_copy_frame<'a>(raw_json: &'a str) -> Result<ZeroCopyLogFrame<'a>, serde_json::Error> {
    serde_json::from_str::<ZeroCopyLogFrame<'a>>(raw_json)
}

// ============================================================================
// Phase 3: High-Throughput Multi-Format Pipeline (JSON, TOML, Bincode)
// ============================================================================

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WirePacket {
    pub sequence_id: u64,
    pub timestamp_ms: u64,
    pub node_id: u16,
    pub metrics: Vec<i32>,
}

pub struct FormatComparison {
    pub json_bytes: usize,
    pub bincode_bytes: usize,
    pub compression_ratio: f64,
}

pub fn benchmark_json_vs_bincode(packet: &WirePacket) -> FormatComparison {
    let json_payload = serde_json::to_vec(packet).expect("JSON serialize");
    let bin_payload = bincode::serialize(packet).expect("Bincode serialize");

    let decoded_bin: WirePacket = bincode::deserialize(&bin_payload).expect("Bincode deserialize");
    assert_eq!(&decoded_bin, packet, "bincode round-trip must be lossless");

    FormatComparison {
        json_bytes: json_payload.len(),
        bincode_bytes: bin_payload.len(),
        compression_ratio: json_payload.len() as f64 / bin_payload.len() as f64,
    }
}

fn main() {
    let packet = WirePacket {
        sequence_id: 42_001,
        timestamp_ms: 1_766_500_000_000,
        node_id: 7,
        metrics: vec![101, 204, 198, 215, 189, 240, 222, 199],
    };
    let cmp = benchmark_json_vs_bincode(&packet);
    println!(
        "JSON: {} bytes | Bincode: {} bytes ({:.2}x smaller)",
        cmp.json_bytes, cmp.bincode_bytes, cmp.compression_ratio
    );
}

// ============================================================================
// Verification Suite (Attributes, Custom Deserializer, Zero-Copy, TOML, Bincode)
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_serde_camel_case_defaults_and_secret_redaction() {
        let incoming = r#"{
            "serviceName": "edge-gateway",
            "listenPort": 8443,
            "apiSecret": "sk_live_top_secret_999"
        }"#;

        let cfg: ServiceConfig = serde_json::from_str(incoming).expect("valid config JSON");
        assert_eq!(cfg.service_name, "edge-gateway");
        assert_eq!(cfg.listen_port, 8443);
        assert_eq!(cfg.timeout_ms, 2_500); // default_timeout_ms applied
        assert_eq!(cfg.region_hint, None);
        assert_eq!(cfg.api_secret, "sk_live_top_secret_999");

        // Serializing must redact apiSecret and omit null regionHint
        let out_json = serde_json::to_string(&cfg).expect("serialize config");
        assert!(!out_json.contains("sk_live_top_secret_999"));
        assert!(!out_json.contains("regionHint"));
        assert!(out_json.contains("\"serviceName\":\"edge-gateway\""));
    }

    #[test]
    fn test_custom_port_deserializer_rejects_privileged_ports() {
        let bad = r#"{"serviceName":"bad-svc","listenPort":80}"#;
        let err = serde_json::from_str::<ServiceConfig>(bad).unwrap_err();
        assert!(err.to_string().contains("privileged port 80 rejected"));
    }

    #[test]
    fn test_internally_tagged_enum_roundtrip() {
        let event = TelemetryEvent::Alert {
            severity: 1,
            message: "high p99 latency".into(),
        };
        let json = serde_json::to_string(&event).expect("serialize tagged enum");
        assert!(json.contains("\"kind\":\"alert\""));
        let decoded: TelemetryEvent = serde_json::from_str(&json).expect("deserialize tagged enum");
        assert_eq!(decoded, event);
    }

    #[test]
    fn test_zero_copy_borrowing_and_toml_config() {
        let raw = r#"{"trace_id":"tr-9876","path":"/v1/infer","status":200}"#;
        let frame = parse_zero_copy_frame(raw).expect("zero-copy parse");
        assert_eq!(frame.trace_id, "tr-9876");
        assert_eq!(frame.path, "/v1/infer");
        assert_eq!(frame.status, 200);

        let toml_src = r#"
            serviceName = "inference-worker"
            listenPort = 9090
            regionHint = "us-east-1"
        "#;
        let cfg: ServiceConfig = toml::from_str(toml_src).expect("valid TOML config");
        assert_eq!(cfg.service_name, "inference-worker");
        assert_eq!(cfg.region_hint.as_deref(), Some("us-east-1"));
    }

    #[test]
    fn test_bincode_is_compact_and_lossless() {
        let packet = WirePacket {
            sequence_id: 99_999,
            timestamp_ms: 1_766_500_123_456,
            node_id: 12,
            metrics: vec![10, 20, 30, 40, 50, 60, 70, 80, 90, 100],
        };
        let cmp = benchmark_json_vs_bincode(&packet);
        assert!(
            cmp.bincode_bytes < cmp.json_bytes,
            "bincode ({}) must be strictly smaller than JSON ({})",
            cmp.bincode_bytes,
            cmp.json_bytes
        );
        assert!(cmp.compression_ratio > 1.5);
    }
}
