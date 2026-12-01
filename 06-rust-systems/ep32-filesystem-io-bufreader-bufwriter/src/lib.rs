//! Modern Rust Systems - Episode 32: Filesystem & Stream I/O
//! BufReader, BufWriter, Path vs PathBuf & High-Throughput Stream Processing

use std::io::{self, BufRead, BufReader, BufWriter, Read, Write};
use std::path::{Component, Path, PathBuf};

// ============================================================================
// Phase 1: Robust Path & PathBuf Operations (Safe Traversal Prevention)
// ============================================================================

#[derive(Debug, PartialEq, Eq)]
pub enum PathSecurityError {
    TraversalAttempted(String),
    InvalidExtension(String),
    EmptyPath,
}

impl std::fmt::Display for PathSecurityError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PathSecurityError::TraversalAttempted(p) => {
                write!(f, "Security violation: Path traversal detected in '{}'", p)
            }
            PathSecurityError::InvalidExtension(ext) => {
                write!(f, "Invalid file extension: expected '.log', got '{}'", ext)
            }
            PathSecurityError::EmptyPath => write!(f, "Path cannot be empty"),
        }
    }
}

impl std::error::Error for PathSecurityError {}

/// Safely joins and canonicalizes a user path within a sandbox directory,
/// preventing directory traversal attacks (e.g. `../../etc/passwd`).
pub fn sanitize_sandbox_path(base_dir: &Path, user_path: &Path) -> Result<PathBuf, PathSecurityError> {
    if user_path.as_os_str().is_empty() {
        return Err(PathSecurityError::EmptyPath);
    }

    let mut sanitized = PathBuf::from(base_dir);
    for component in user_path.components() {
        match component {
            Component::Normal(part) => sanitized.push(part),
            Component::CurDir => {} // ignore '.'
            Component::ParentDir => {
                return Err(PathSecurityError::TraversalAttempted(
                    user_path.display().to_string(),
                ));
            }
            Component::RootDir | Component::Prefix(_) => {
                return Err(PathSecurityError::TraversalAttempted(
                    user_path.display().to_string(),
                ));
            }
        }
    }

    if let Some(ext) = sanitized.extension() {
        if ext != "log" && ext != "txt" && ext != "bin" {
            return Err(PathSecurityError::InvalidExtension(
                ext.to_string_lossy().to_string(),
            ));
        }
    }

    Ok(sanitized)
}

// ============================================================================
// Phase 2: High-Performance Buffered Streaming (BufReader & BufWriter)
// ============================================================================

/// Configuration for buffered stream operations.
pub struct StreamConfig {
    pub buffer_capacity: usize,
}

impl Default for StreamConfig {
    fn default() -> Self {
        Self {
            buffer_capacity: 8 * 1024, // 8KB standard Rust buffer size
        }
    }
}

/// Copies data from a `Read` source to a `Write` destination using internal buffering,
/// returning the total number of bytes transferred and an Adler-32 rolling checksum.
pub fn stream_with_checksum<R: Read, W: Write>(
    reader: &mut R,
    writer: &mut W,
    config: &StreamConfig,
) -> io::Result<(usize, u32)> {
    let mut buf_reader = BufReader::with_capacity(config.buffer_capacity, reader);
    let mut buf_writer = BufWriter::with_capacity(config.buffer_capacity, writer);

    let mut buffer = vec![0u8; config.buffer_capacity];
    let mut total_bytes = 0;
    let mut s1 = 1u32;
    let mut s2 = 0u32;

    loop {
        let bytes_read = buf_reader.read(&mut buffer)?;
        if bytes_read == 0 {
            break;
        }

        buf_writer.write_all(&buffer[..bytes_read])?;
        total_bytes += bytes_read;

        // Rolling Adler-32 checksum calculation
        for &byte in &buffer[..bytes_read] {
            s1 = (s1 + byte as u32) % 65521;
            s2 = (s2 + s1) % 65521;
        }
    }

    // Critical: BufWriter holds up to buffer_capacity bytes in user-space RAM!
    // An explicit flush guarantees all buffered bytes are dispatched to kernel buffers.
    buf_writer.flush()?;

    let checksum = (s2 << 16) | s1;
    Ok((total_bytes, checksum))
}

// ============================================================================
// Phase 3: Structured Record Streaming with Zero-Allocation Lines
// ============================================================================

#[derive(Debug, PartialEq, Eq)]
pub struct StructuredRecord {
    pub id: u64,
    pub level: String,
    pub payload: String,
}

/// Writes structured records line by line using `BufWriter`.
pub fn write_records<W: Write>(
    writer: &mut W,
    records: &[StructuredRecord],
) -> io::Result<usize> {
    let mut buf_writer = BufWriter::new(writer);
    let mut bytes_written = 0;

    for record in records {
        let line = format!("{}|{}|{}\n", record.id, record.level, record.payload);
        buf_writer.write_all(line.as_bytes())?;
        bytes_written += line.len();
    }

    buf_writer.flush()?;
    Ok(bytes_written)
}

/// Reads structured records line by line using `BufRead::read_line` with buffer reuse.
pub fn parse_records_streaming<R: Read>(reader: &mut R) -> io::Result<Vec<StructuredRecord>> {
    let mut buf_reader = BufReader::new(reader);
    let mut records = Vec::new();
    let mut line_buf = String::new();

    while buf_reader.read_line(&mut line_buf)? > 0 {
        let trimmed = line_buf.trim_end();
        if !trimmed.is_empty() {
            let mut parts = trimmed.splitn(3, '|');
            if let (Some(id_str), Some(level), Some(payload)) =
                (parts.next(), parts.next(), parts.next())
            {
                if let Ok(id) = id_str.parse::<u64>() {
                    records.push(StructuredRecord {
                        id,
                        level: level.to_string(),
                        payload: payload.to_string(),
                    });
                }
            }
        }
        line_buf.clear(); // Reuse allocation!
    }

    Ok(records)
}

// ============================================================================
// Unit Tests
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn test_path_sanitization_valid() {
        let base = Path::new("/var/log/app");
        let user = Path::new("audit/access.log");
        let result = sanitize_sandbox_path(base, user).unwrap();

        assert_eq!(result, PathBuf::from("/var/log/app/audit/access.log"));
    }

    #[test]
    fn test_path_sanitization_traversal_rejection() {
        let base = Path::new("/var/log/app");
        let malicious = Path::new("../../etc/shadow.log");
        let err = sanitize_sandbox_path(base, malicious).unwrap_err();

        assert!(matches!(err, PathSecurityError::TraversalAttempted(_)));
    }

    #[test]
    fn test_path_sanitization_invalid_extension() {
        let base = Path::new("/var/log/app");
        let bad_ext = Path::new("script.sh");
        let err = sanitize_sandbox_path(base, bad_ext).unwrap_err();

        assert_eq!(
            err,
            PathSecurityError::InvalidExtension("sh".to_string())
        );
    }

    #[test]
    fn test_stream_checksum_and_buffering() {
        let input_data = b"Hello world! Streaming with BufReader and BufWriter in Rust systems.";
        let mut source = Cursor::new(input_data);
        let mut sink = Vec::new();
        let config = StreamConfig {
            buffer_capacity: 16,
        };

        let (bytes, checksum) = stream_with_checksum(&mut source, &mut sink, &config).unwrap();

        assert_eq!(bytes, input_data.len());
        assert_eq!(sink.as_slice(), input_data.as_slice());
        assert_ne!(checksum, 0);
    }

    #[test]
    fn test_record_writing_and_streaming_parse() {
        let records = vec![
            StructuredRecord {
                id: 101,
                level: "INFO".to_string(),
                payload: "Worker node connected".to_string(),
            },
            StructuredRecord {
                id: 102,
                level: "WARN".to_string(),
                payload: "Memory pressure detected".to_string(),
            },
            StructuredRecord {
                id: 103,
                level: "ERROR".to_string(),
                payload: "Connection reset by peer".to_string(),
            },
        ];

        let mut storage = Vec::new();
        let bytes_written = write_records(&mut storage, &records).unwrap();
        assert!(bytes_written > 0);

        let mut reader = Cursor::new(storage);
        let parsed = parse_records_streaming(&mut reader).unwrap();

        assert_eq!(parsed.len(), 3);
        assert_eq!(parsed, records);
    }
}
