package config

import (
	"encoding/base64"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

type Config struct {
	Port             string
	BindAddr         string
	DatabaseURL      string
	RedisURL         string
	MLServiceURL     string
	EncryptionKey    []byte
	StoreMode        string // "postgres" | "memory" (auto: memory when DATABASE_URL empty/unreachable)
	SeedDemo         bool
	OpenAIBaseURL    string
	AnthropicBaseURL string
	CompatBaseURL    string
	CORSOrigin       string
	SecureCookies    bool

	// ContextDrop is the embedded context-compression engine. The gateway
	// calls its loopback HTTP API before forwarding tool output upstream.
	ContextDropEnabled       bool
	ContextDropURL           string
	ContextDropMinBytes      int
	ContextDropMaxBytes      int
	ContextDropStrategy      string
	ContextDropInputFormat   string
	ContextDropRoles         []string
	ContextDropTimeout       time.Duration
	ContextDropMinSavingsPct float64
	ContextDropPreserve      []string
}

func Load() (*Config, error) {
	c := &Config{
		Port:             envOr("PORT", "8080"),
		BindAddr:         envOr("BIND_ADDR", "127.0.0.1"),
		DatabaseURL:      os.Getenv("DATABASE_URL"),
		RedisURL:         envOr("REDIS_URL", "redis://localhost:6379/0"),
		MLServiceURL:     os.Getenv("ML_SERVICE_URL"),
		StoreMode:        envOr("STORE", ""),
		SeedDemo:         os.Getenv("SEED_DEMO") == "true" || os.Getenv("SEED_DEMO") == "1",
		OpenAIBaseURL:    envOr("OPENAI_BASE_URL", "https://api.openai.com/v1"),
		AnthropicBaseURL: envOr("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
		CompatBaseURL:    os.Getenv("OPENAI_COMPAT_BASE_URL"),
		CORSOrigin:       envOr("CORS_ORIGIN", "http://localhost:3000"),
		SecureCookies:    os.Getenv("COOKIE_SECURE") == "true" || os.Getenv("COOKIE_SECURE") == "1",

		ContextDropEnabled:       envBool("CONTEXTDROP_ENABLED", true),
		ContextDropURL:           envOr("CONTEXTDROP_URL", "http://127.0.0.1:8787"),
		ContextDropMinBytes:      envInt("CONTEXTDROP_MIN_BYTES", 4096),
		ContextDropMaxBytes:      envInt("CONTEXTDROP_MAX_BYTES", 1_000_000),
		ContextDropStrategy:      envOr("CONTEXTDROP_STRATEGY", "balanced"),
		ContextDropInputFormat:   envOr("CONTEXTDROP_INPUT_FORMAT", "auto"),
		ContextDropRoles:         envList("CONTEXTDROP_ROLES", []string{"tool"}),
		ContextDropTimeout:       time.Duration(envInt("CONTEXTDROP_TIMEOUT_MS", 1500)) * time.Millisecond,
		ContextDropMinSavingsPct: envFloat("CONTEXTDROP_MIN_SAVINGS_PCT", 5),
		ContextDropPreserve:      envList("CONTEXTDROP_PRESERVE_PATTERNS", nil),
	}
	enc := os.Getenv("ENCRYPTION_KEY")
	if enc == "" {
		// DEVELOPMENT-ONLY fallback. Production must set ENCRYPTION_KEY.
		// Provider secrets stored with this key are marked dev-only.
		c.EncryptionKey = []byte("dev-only-32-byte-key-0123456789ab")
	} else {
		if b, err := base64.StdEncoding.DecodeString(enc); err == nil && len(b) == 32 {
			c.EncryptionKey = b
		} else if len(enc) == 32 {
			c.EncryptionKey = []byte(enc)
		} else {
			return nil, fmt.Errorf("ENCRYPTION_KEY must be base64 of 32 bytes or a 32-char string")
		}
	}
	if c.StoreMode == "" {
		if c.DatabaseURL == "" {
			c.StoreMode = "memory"
		} else {
			c.StoreMode = "postgres"
		}
	}
	return c, nil
}

func envOr(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func envBool(k string, d bool) bool {
	v := strings.TrimSpace(strings.ToLower(os.Getenv(k)))
	if v == "" {
		return d
	}
	return v == "true" || v == "1" || v == "yes" || v == "on"
}

func envInt(k string, d int) int {
	v := strings.TrimSpace(os.Getenv(k))
	if v == "" {
		return d
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return d
	}
	return n
}

func envFloat(k string, d float64) float64 {
	v := strings.TrimSpace(os.Getenv(k))
	if v == "" {
		return d
	}
	f, err := strconv.ParseFloat(v, 64)
	if err != nil {
		return d
	}
	return f
}

func envList(k string, d []string) []string {
	v := strings.TrimSpace(os.Getenv(k))
	if v == "" {
		return d
	}
	parts := strings.Split(v, ",")
	out := make([]string, 0, len(parts))
	for _, p := range parts {
		if p = strings.TrimSpace(p); p != "" {
			out = append(out, p)
		}
	}
	if len(out) == 0 {
		return d
	}
	return out
}
