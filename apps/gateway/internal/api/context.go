package api

import (
	"context"
	"net/http"
	"time"
)

// handleContext serves the combined ContextDrop view: automatic compression
// telemetry, recent passes, engine health, and the active policy.
func (s *Server) handleContext(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeErr(w, r, 405, "method_not_allowed", "Use GET.")
		return
	}
	_, o, ok := s.requireSession(w, r)
	if !ok {
		return
	}

	window := 30 * 24 * time.Hour
	summary, err := s.store.CompressionSummary(o, time.Now().Add(-window))
	if err != nil {
		writeErr(w, r, 500, "internal", "Could not read compression summary.")
		return
	}
	allTime, err := s.store.CompressionSummary(o, time.Time{})
	if err != nil {
		writeErr(w, r, 500, "internal", "Could not read compression totals.")
		return
	}
	recent, err := s.store.ListCompressions(o, 50)
	if err != nil {
		writeErr(w, r, 500, "internal", "Could not read compression records.")
		return
	}

	engine := map[string]any{
		"url":       s.cfg.ContextDropURL,
		"reachable": false,
	}
	if s.contextDrop != nil {
		ctx, cancel := context.WithTimeout(r.Context(), 800*time.Millisecond)
		h, herr := s.contextDrop.CheckHealth(ctx)
		cancel()
		if herr != nil {
			engine["error"] = herr.Error()
		} else {
			engine["reachable"] = true
			engine["status"] = h.Status
			engine["engine_version"] = h.EngineVersion
			engine["api_version"] = h.APIVersion
			engine["max_input_bytes"] = h.MaxInputBytes
		}
	} else {
		engine["error"] = "contextdrop is not configured"
	}

	writeJSON(w, 200, map[string]any{
		"window_days": 30,
		"summary":     summary,
		"all_time":    allTime,
		"recent":      recent,
		"engine":      engine,
		"config": map[string]any{
			"enabled":             s.cfg.ContextDropEnabled,
			"min_bytes":           s.cfg.ContextDropMinBytes,
			"max_bytes":           s.cfg.ContextDropMaxBytes,
			"strategy":            s.cfg.ContextDropStrategy,
			"roles":               s.cfg.ContextDropRoles,
			"min_savings_percent": s.cfg.ContextDropMinSavingsPct,
			"timeout_ms":          s.cfg.ContextDropTimeout.Milliseconds(),
		},
		"note": "Compression metrics measure message bytes and estimated tokens before forwarding. They are not a provider billing guarantee, and protected evidence is always checked before output is used.",
	})
}
