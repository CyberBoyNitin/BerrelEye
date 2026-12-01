-- 003: ContextDrop automatic compression telemetry.
-- Only sizes and counts are stored. Compressed content is never persisted.
CREATE TABLE IF NOT EXISTS request_compression (
  id TEXT PRIMARY KEY,
  organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  messages_compressed INT NOT NULL DEFAULT 0,
  original_bytes INT NOT NULL DEFAULT 0,
  compressed_bytes INT NOT NULL DEFAULT 0,
  bytes_saved INT NOT NULL DEFAULT 0,
  tokens_saved INT NOT NULL DEFAULT 0,
  strategy TEXT NOT NULL DEFAULT 'balanced',
  fallback BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_request_compression_org_created
  ON request_compression(organization_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_request_compression_request
  ON request_compression(request_id);
