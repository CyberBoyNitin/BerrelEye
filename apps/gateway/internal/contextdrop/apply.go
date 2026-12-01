package contextdrop

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/CyberBoyNitin/BerrelEye/apps/gateway/internal/models"
)

// Stats describes one request's automatic compression pass.
type Stats struct {
	Enabled         bool    `json:"enabled"`
	Considered      int     `json:"considered"`
	Messages        int     `json:"messages_compressed"`
	OriginalBytes   int     `json:"original_bytes"`
	CompressedBytes int     `json:"compressed_bytes"`
	BytesSaved      int     `json:"bytes_saved"`
	TokensSaved     int     `json:"tokens_saved"`
	Fallbacks       int     `json:"fallbacks"`
	NoOps           int     `json:"no_ops"`
	Applied         bool    `json:"applied"`
	Strategy        string  `json:"strategy"`
	ReductionPct    float64 `json:"reduction_percent"`
	DurationMs      int64   `json:"duration_ms"`
	Err             string  `json:"error,omitempty"`
}

// Apply compresses eligible messages in place. It never returns an error:
// compression is an optimization, so any failure leaves the original content
// untouched and is reported in Stats for observability.
func Apply(ctx context.Context, client *Client, opts Options, msgs []models.ChatMessage) Stats {
	start := time.Now()
	stats := Stats{Enabled: opts.Enabled, Strategy: opts.Strategy}
	defer func() { stats.DurationMs = time.Since(start).Milliseconds() }()

	if !opts.Enabled || client == nil || len(msgs) == 0 {
		return stats
	}
	minBytes := opts.MinBytes
	if minBytes <= 0 {
		minBytes = 4096
	}
	maxBytes := opts.MaxBytes
	if maxBytes <= 0 || maxBytes > DefaultMaxInputBytes {
		maxBytes = DefaultMaxInputBytes
	}
	roles := roleSet(opts.Roles)
	if len(roles) == 0 {
		roles = map[string]bool{"tool": true}
	}
	timeout := opts.Timeout
	if timeout <= 0 {
		timeout = 1500 * time.Millisecond
	}
	strategy := opts.Strategy
	if strategy == "" {
		strategy = "balanced"
	}
	format := opts.InputFormat
	if format == "" {
		format = "auto"
	}

	for i := range msgs {
		role := strings.ToLower(strings.TrimSpace(msgs[i].Role))
		if !roles[role] {
			continue
		}
		original := msgs[i].Content
		if len(original) < minBytes || len(original) > maxBytes {
			continue
		}
		if !client.Allow() {
			stats.Err = "contextdrop circuit breaker is open"
			stats.Fallbacks++
			break
		}
		stats.Considered++

		callCtx, cancel := context.WithTimeout(ctx, timeout)
		result, err := client.Compress(callCtx, original, Options{
			Strategy:         strategy,
			InputFormat:      format,
			MaxBytes:         maxBytes,
			PreservePatterns: opts.PreservePatterns,
		})
		cancel()
		if err != nil {
			// Fail open: keep the original and stop hammering the engine.
			stats.Err = err.Error()
			stats.Fallbacks++
			break
		}
		if result.FallbackUsed {
			stats.Fallbacks++
			continue
		}
		if !result.Preservation.Passed {
			// Never forward output whose protected evidence did not survive.
			stats.Fallbacks++
			continue
		}
		if !result.TransformationApplied || result.Output == "" || len(result.Output) >= len(original) {
			stats.NoOps++
			continue
		}
		saved := len(original) - len(result.Output)
		pct := float64(saved) * 100 / float64(len(original))
		if pct < opts.MinSavingsPct {
			stats.NoOps++
			continue
		}
		msgs[i].Content = result.Output
		stats.Messages++
		stats.OriginalBytes += len(original)
		stats.CompressedBytes += len(result.Output)
		stats.BytesSaved += saved
		if result.Metrics.TokensSaved > 0 {
			stats.TokensSaved += int(result.Metrics.TokensSaved)
		}
	}
	stats.Applied = stats.Messages > 0
	if stats.OriginalBytes > 0 {
		stats.ReductionPct = float64(stats.BytesSaved) * 100 / float64(stats.OriginalBytes)
	}
	return stats
}

func roleSet(roles []string) map[string]bool {
	out := make(map[string]bool, len(roles))
	for _, role := range roles {
		if role = strings.ToLower(strings.TrimSpace(role)); role != "" {
			out[role] = true
		}
	}
	return out
}

// Reason renders a compact, user-visible explanation for request detail pages.
func (s Stats) Reason() string {
	if !s.Applied {
		return ""
	}
	return fmt.Sprintf("contextdrop: %d message(s), %d -> %d bytes (-%.1f%%), %d token(s) saved",
		s.Messages, s.OriginalBytes, s.CompressedBytes, s.ReductionPct, s.TokensSaved)
}
