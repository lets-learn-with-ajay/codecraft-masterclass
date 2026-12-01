//! Modern Rust Systems - Episode 32: Filesystem & Stream I/O
//! BufReader, BufWriter, Path vs PathBuf & Fast Streams

use std::io::Cursor;
use std::path::Path;

use ep32_filesystem_io::{
    parse_records_streaming, sanitize_sandbox_path, stream_with_checksum,
    StreamConfig, StructuredRecord, write_records,
};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    println!("🦀 Modern Rust Systems - Episode 32: Filesystem & Stream I/O");
    println!("{}", "=".repeat(60));

    // Phase 1: Safe Path Handling
    let base_sandbox = Path::new("/var/log/engine");
    let user_request = Path::new("cluster_metrics.log");
    let safe_path = sanitize_sandbox_path(base_sandbox, user_request)?;
    println!("1. Path Sanitization:");
    println!("   Base Sandbox: {}", base_sandbox.display());
    println!("   User Input:   {}", user_request.display());
    println!("   Target Path:  {}", safe_path.display());

    // Phase 2: Structured Log Records Serialization via BufWriter
    println!("\n2. Writing Structured Records with BufWriter:");
    let records = vec![
        StructuredRecord {
            id: 1,
            level: "INFO".to_string(),
            payload: "Cluster partition initialized".to_string(),
        },
        StructuredRecord {
            id: 2,
            level: "DEBUG".to_string(),
            payload: "Heartbeat received from 10.0.0.42".to_string(),
        },
        StructuredRecord {
            id: 3,
            level: "WARN".to_string(),
            payload: "Disk usage above 85% on volume /data".to_string(),
        },
    ];

    let mut byte_sink = Vec::new();
    let bytes_written = write_records(&mut byte_sink, &records)?;
    println!("   Records Written: {} ({} bytes transferred)", records.len(), bytes_written);

    // Phase 3: Zero-Allocation Streaming Parser via BufReader
    println!("\n3. Streaming Parse with BufReader (Zero-Allocation Buffer Reuse):");
    let mut byte_source = Cursor::new(&byte_sink);
    let parsed_records = parse_records_streaming(&mut byte_source)?;
    for record in &parsed_records {
        println!("   [{}] #{}: {}", record.level, record.id, record.payload);
    }

    // Phase 4: High-Performance Buffered Stream Transfer with Rolling Checksum
    println!("\n4. Chunked Stream Transfer with Rolling Adler-32 Checksum:");
    let config = StreamConfig { buffer_capacity: 64 };
    let mut read_cursor = Cursor::new(&byte_sink);
    let mut copy_sink = Vec::new();
    let (transferred, checksum) = stream_with_checksum(&mut read_cursor, &mut copy_sink, &config)?;
    println!("   Transferred: {} bytes", transferred);
    println!("   Checksum:    0x{:08X}", checksum);
    println!("   Integrity:   {}", if copy_sink == byte_sink { "VERIFIED (100% match)" } else { "FAILED" });

    println!("{}", "=".repeat(60));
    println!("All filesystem and stream I/O operations completed cleanly!");
    Ok(())
}
