// Package contextdrop integrates the ContextDrop deterministic compression
// engine into the BerrelEye request lifecycle.
//
// The gateway talks to the loopback ContextDrop HTTP API. Compression is
// fail-open: if the engine is unavailable, slow, or returns a result that did
// not preserve protected evidence, the original message is forwarded unchanged.
package contextdrop

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/CyberBoyNitin/BerrelEye/apps/gateway/internal/config"
)

const (
	// DefaultMaxInputBytes mirrors ContextDrop's hard per-call input limit.
	DefaultMaxInputBytes = 1_000_000

	breakerThreshold = 3
	breakerCooldown  = 30 * time.Second
)

// Options controls automatic compression inside the gateway.
type Options struct {
	Enabled          bool
	URL              string
	MinBytes         int
	MaxBytes         int
	Strategy         string
	InputFormat      string
	Roles            []string
	Timeout          time.Duration
	MinSavingsPct    float64
	PreservePatterns []string
}

// OptionsFromConfig maps the process configuration into compression options.
func OptionsFromConfig(cfg *config.Config) Options {
	if cfg == nil {
		return Options{}
	}
	return Options{
		Enabled:          cfg.ContextDropEnabled,
		URL:              cfg.ContextDropURL,
		MinBytes:         cfg.ContextDropMinBytes,
		MaxBytes:         cfg.ContextDropMaxBytes,
		Strategy:         cfg.ContextDropStrategy,
		InputFormat:      cfg.ContextDropInputFormat,
		Roles:            cfg.ContextDropRoles,
		Timeout:          cfg.ContextDropTimeout,
		MinSavingsPct:    cfg.ContextDropMinSavingsPct,
		PreservePatterns: cfg.ContextDropPreserve,
	}
}

// Client is a small HTTP client for the ContextDrop local API.
type Client struct {
	url  string
	http *http.Client

	mu        sync.Mutex
	failures  int
	openUntil time.Time
	lastError string
}

// New returns a client for baseURL. A zero timeout uses five seconds.
func New(baseURL string, timeout time.Duration) *Client {
	if timeout <= 0 {
		timeout = 5 * time.Second
	}
	return &Client{
		url:  strings.TrimRight(baseURL, "/"),
		http: &http.Client{Timeout: timeout},
	}
}

// URL reports the configured engine base URL.
func (c *Client) URL() string {
	if c == nil {
		return ""
	}
	return c.url
}

// Allow reports whether the circuit breaker permits another attempt.
func (c *Client) Allow() bool {
	if c == nil {
		return false
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	return time.Now().After(c.openUntil)
}

// LastError reports the most recent transport or protocol error.
func (c *Client) LastError() string {
	if c == nil {
		return ""
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.lastError
}

func (c *Client) record(ok bool, err error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if ok {
		c.failures = 0
		c.openUntil = time.Time{}
		c.lastError = ""
		return
	}
	c.failures++
	if err != nil {
		c.lastError = err.Error()
	}
	if c.failures >= breakerThreshold {
		c.openUntil = time.Now().Add(breakerCooldown)
	}
}

type compressRequest struct {
	Text             string   `json:"text"`
	Strategy         string   `json:"strategy,omitempty"`
	InputFormat      string   `json:"input_format,omitempty"`
	PreservePatterns []string `json:"preserve_patterns,omitempty"`
	MaxInputBytes    int      `json:"max_input_bytes,omitempty"`
}

// Result is the subset of ContextDrop's compression report the gateway uses.
type Result struct {
	Output   string `json:"output"`
	Strategy string `json:"strategy"`
	Metrics  struct {
		OriginalBytes  int   `json:"original_bytes"`
		OutputBytes    int   `json:"output_bytes"`
		BytesSaved     int64 `json:"bytes_saved"`
		OriginalTokens int   `json:"original_tokens"`
		OutputTokens   int   `json:"output_tokens"`
		TokensSaved    int64 `json:"tokens_saved"`
	} `json:"metrics"`
	Preservation struct {
		Passed bool `json:"passed"`
	} `json:"preservation"`
	FallbackUsed          bool   `json:"fallback_used"`
	FallbackReason        string `json:"fallback_reason"`
	TransformationApplied bool   `json:"transformation_applied"`
}

// Compress sends one text payload to ContextDrop.
func (c *Client) Compress(ctx context.Context, text string, opts Options) (*Result, error) {
	if c == nil {
		return nil, fmt.Errorf("contextdrop client is nil")
	}
	if !c.Allow() {
		return nil, fmt.Errorf("contextdrop circuit breaker is open: %s", c.LastError())
	}
	maxBytes := opts.MaxBytes
	if maxBytes <= 0 || maxBytes > DefaultMaxInputBytes {
		maxBytes = DefaultMaxInputBytes
	}
	body, err := json.Marshal(compressRequest{
		Text:             text,
		Strategy:         opts.Strategy,
		InputFormat:      opts.InputFormat,
		PreservePatterns: opts.PreservePatterns,
		MaxInputBytes:    maxBytes,
	})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.url+"/api/compress", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json")

	resp, err := c.http.Do(req)
	if err != nil {
		c.record(false, err)
		return nil, err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		msg, _ := io.ReadAll(io.LimitReader(resp.Body, 2048))
		err := fmt.Errorf("contextdrop returned %d: %s", resp.StatusCode, strings.TrimSpace(string(msg)))
		c.record(false, err)
		return nil, err
	}
	var result Result
	if err := json.NewDecoder(io.LimitReader(resp.Body, 8<<20)).Decode(&result); err != nil {
		c.record(false, err)
		return nil, fmt.Errorf("decode contextdrop response: %w", err)
	}
	c.record(true, nil)
	return &result, nil
}

// Health is the subset of ContextDrop's /api/health response used by the
// dashboard and readiness checks.
type Health struct {
	Status        string `json:"status"`
	APIVersion    int    `json:"api_version"`
	EngineVersion string `json:"engine_version"`
	MaxInputBytes int    `json:"max_input_bytes"`
}

// CheckHealth probes the engine without tripping the compression breaker.
func (c *Client) CheckHealth(ctx context.Context) (*Health, error) {
	if c == nil {
		return nil, fmt.Errorf("contextdrop client is nil")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.url+"/api/health", nil)
	if err != nil {
		return nil, err
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("contextdrop health returned %d", resp.StatusCode)
	}
	var h Health
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&h); err != nil {
		return nil, err
	}
	return &h, nil
}
