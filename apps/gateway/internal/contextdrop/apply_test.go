package contextdrop

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/CyberBoyNitin/BerrelEye/apps/gateway/internal/models"
)

func testServer(t *testing.T, handler http.HandlerFunc) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	return srv
}

func TestApplyCompressesToolMessagesOnly(t *testing.T) {
	var got compressRequest
	srv := testServer(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/compress" {
			t.Errorf("unexpected path %s", r.URL.Path)
		}
		if err := json.NewDecoder(r.Body).Decode(&got); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"output":      "short log\nERROR boom",
			"strategy":    "balanced",
			"metrics":     map[string]any{"original_bytes": 200, "output_bytes": 20, "tokens_saved": 40},
			"preservation": map[string]any{"passed": true},
			"fallback_used": false, "transformation_applied": true,
		})
	})
	c := New(srv.URL, time.Second)
	msgs := []models.ChatMessage{
		{Role: "user", Content: strings.Repeat("u", 500)},
		{Role: "tool", Content: strings.Repeat("noise\n", 100) + "ERROR boom"},
	}
	stats := Apply(context.Background(), c, Options{
		Enabled: true, MinBytes: 100, MaxBytes: 10000, Strategy: "balanced",
		Roles: []string{"tool"}, Timeout: time.Second, MinSavingsPct: 1,
	}, msgs)
	if !stats.Applied || stats.Messages != 1 {
		t.Fatalf("expected one compressed message, got %+v", stats)
	}
	if msgs[0].Content != strings.Repeat("u", 500) {
		t.Fatal("user message must not be modified")
	}
	if msgs[1].Content != "short log\nERROR boom" {
		t.Fatalf("tool message not replaced: %q", msgs[1].Content)
	}
	if stats.BytesSaved <= 0 || stats.TokensSaved != 40 {
		t.Fatalf("unexpected stats: %+v", stats)
	}
	if got.Strategy != "balanced" || got.InputFormat != "auto" {
		t.Fatalf("unexpected request options: %+v", got)
	}
}

func TestApplyKeepsOriginalOnFallback(t *testing.T) {
	srv := testServer(t, func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"output": "unchanged", "fallback_used": true, "fallback_reason": "no safe reduction",
			"transformation_applied": false, "preservation": map[string]any{"passed": false},
		})
	})
	c := New(srv.URL, time.Second)
	original := strings.Repeat("x", 200)
	msgs := []models.ChatMessage{{Role: "tool", Content: original}}
	stats := Apply(context.Background(), c, Options{Enabled: true, MinBytes: 100, Roles: []string{"tool"}}, msgs)
	if stats.Applied || msgs[0].Content != original {
		t.Fatalf("fallback must leave original intact: %+v", stats)
	}
	if stats.Fallbacks != 1 {
		t.Fatalf("expected one fallback, got %+v", stats)
	}
}

func TestApplyRejectsFailedPreservation(t *testing.T) {
	srv := testServer(t, func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"output": "tiny", "fallback_used": false, "transformation_applied": true,
			"preservation": map[string]any{"passed": false},
		})
	})
	c := New(srv.URL, time.Second)
	original := strings.Repeat("x", 200)
	msgs := []models.ChatMessage{{Role: "tool", Content: original}}
	stats := Apply(context.Background(), c, Options{Enabled: true, MinBytes: 100, Roles: []string{"tool"}}, msgs)
	if stats.Applied || msgs[0].Content != original {
		t.Fatalf("failed preservation must leave original intact: %+v", stats)
	}
}

func TestApplyFailsOpenAndOpensBreaker(t *testing.T) {
	calls := 0
	srv := testServer(t, func(w http.ResponseWriter, r *http.Request) {
		calls++
		http.Error(w, "engine down", http.StatusInternalServerError)
	})
	c := New(srv.URL, time.Second)
	original := strings.Repeat("x", 200)
	for i := 0; i < 4; i++ {
		msgs := []models.ChatMessage{{Role: "tool", Content: original}}
		stats := Apply(context.Background(), c, Options{Enabled: true, MinBytes: 100, Roles: []string{"tool"}}, msgs)
		if stats.Applied || msgs[0].Content != original {
			t.Fatalf("failure must fail open: %+v", stats)
		}
		if stats.Err == "" {
			t.Fatal("expected error in stats")
		}
	}
	if calls != breakerThreshold {
		t.Fatalf("expected breaker to stop after %d calls, got %d", breakerThreshold, calls)
	}
}

func TestApplyRespectsMinimumSavings(t *testing.T) {
	srv := testServer(t, func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"output": strings.Repeat("y", 99), "fallback_used": false, "transformation_applied": true,
			"preservation": map[string]any{"passed": true},
		})
	})
	c := New(srv.URL, time.Second)
	original := strings.Repeat("x", 100)
	msgs := []models.ChatMessage{{Role: "tool", Content: original}}
	stats := Apply(context.Background(), c, Options{
		Enabled: true, MinBytes: 50, Roles: []string{"tool"}, MinSavingsPct: 5,
	}, msgs)
	if stats.Applied || msgs[0].Content != original {
		t.Fatalf("1%% saving must be rejected: %+v", stats)
	}
}

func TestClientHealth(t *testing.T) {
	srv := testServer(t, func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{"status": "ok", "api_version": 1, "engine_version": "0.1.0"})
	})
	h, err := New(srv.URL, time.Second).CheckHealth(context.Background())
	if err != nil || h.Status != "ok" || h.EngineVersion != "0.1.0" {
		t.Fatalf("unexpected health: %+v %v", h, err)
	}
}
