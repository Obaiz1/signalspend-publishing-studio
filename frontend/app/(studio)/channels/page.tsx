"use client";

import { Plug, RefreshCw, ShieldCheck, Unplug } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { SimBadge } from "@/components/status";
import { Busy, Dialog, Empty, LoadingPage, Notice, PageHead, Panel } from "@/components/ui";
import { api, ApiError, errorText } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession, useTimezone } from "@/lib/session";
import type { Channel, ChannelList } from "@/lib/types";

const REASONS: Record<string, string> = {
  connected: "Channel connected. Nothing has been published — each upload still needs its own schedule and approval.",
  consent_denied: "You declined the permission request, so nothing was connected.",
  state_missing: "The sign-in response was incomplete. Start the connection again from this page.",
  state_invalid: "That sign-in link isn't valid. Start the connection again from this page.",
  state_replayed: "That sign-in response was already used. Start the connection again if needed.",
  state_expired: "The sign-in took longer than 10 minutes and expired. Try again.",
  session_mismatch: "The sign-in was started from a different browser session, so it was refused for your safety.",
  provider_error: "Google reported an error during sign-in. Try again in a moment.",
  code_missing: "Google didn't return an authorization code. Try again.",
  exchange_failed: "The authorization couldn't be completed with Google. Try again.",
  partial_scopes: "Not all requested permissions were granted. Uploading needs the YouTube permission — reconnect and keep it ticked.",
  channel_lookup_failed: "Signed in, but the channel couldn't be read. Try again.",
  no_channel: "That Google account has no YouTube channel. Create one in YouTube first.",
  ambiguous_channel: "That account manages several channels. Choose a single channel (brand account) when signing in.",
  wrong_channel: "You signed in to a different channel than the one being reconnected. Reconnect with the original channel.",
  no_refresh_token: "Google didn't grant offline access, so scheduled uploads couldn't run while you're away. Remove the app's access in your Google account settings, then connect again.",
};

function ImpactDialog({ channel, onClose, onDone }: { channel: Channel; onClose: () => void; onDone: (msg: string) => void }) {
  const impact = useApi<{ local_only: Item[]; in_flight: Item[]; armed: Item[]; remote_private: Item[] }>(`/channels/${channel.id}/impact`);
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const i = impact.data;
  const blocked = !!i?.in_flight.length;
  return (
    <Dialog
      open
      wide
      title={`Disconnect ${channel.channel_title}?`}
      onClose={onClose}
      footer={
        <>
          <button className="btn ghost" type="button" onClick={onClose} disabled={busy}>
            Keep connected
          </button>
          <button
            className="btn danger"
            type="button"
            disabled={!i || busy || blocked || (!!i.armed.length && !ack)}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                const r = await api<{ cancelled_schedules: number; google_access_revoked: boolean }>(`/channels/${channel.id}`, {
                  method: "DELETE",
                  body: { acknowledge_armed: ack },
                });
                onDone(`Disconnected. ${r.cancelled_schedules} local schedule(s) cancelled. Stored tokens were erased${r.google_access_revoked ? " and access was revoked" : ""}.`);
              } catch (e) {
                setError(errorText(e));
              } finally {
                setBusy(false);
              }
            }}
          >
            Disconnect and erase tokens
          </button>
        </>
      }
    >
      {!i ? (
        impact.error ? <Notice tone="error">{impact.error}</Notice> : <Busy text="Checking which schedules are affected…" />
      ) : (
        <>
          <p className="muted" style={{ margin: 0 }}>Disconnecting revokes this app&apos;s access and erases the encrypted tokens. Videos already on YouTube stay there.</p>
          {blocked && (
            <Notice tone="warn" title="Uploads are in progress">
              {i.in_flight.length} upload(s) are running right now. Wait for them to finish or cancel them in the queue first.
            </Notice>
          )}
          {!!i.local_only.length && <Notice tone="info">{i.local_only.length} schedule(s) that haven&apos;t uploaded anything yet will be cancelled.</Notice>}
          {!!i.remote_private.length && <Notice tone="info">{i.remote_private.length} video(s) already uploaded privately stay private on YouTube.</Notice>}
          {!!i.armed.length && (
            <Notice tone="warn" title="Releases are already scheduled on YouTube">
              {i.armed.length} video(s) will still go public at their scheduled time, because YouTube holds that schedule. After disconnecting, this app can no longer change or cancel them — use YouTube Studio.
              <label className="check" style={{ marginTop: 8 }}>
                <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> I understand these releases stay scheduled on YouTube
              </label>
            </Notice>
          )}
          {error && <Notice tone="error">{error}</Notice>}
        </>
      )}
    </Dialog>
  );
}
type Item = { id: string; title: string; label: string; scheduled_at_utc: string };

function ChannelsView() {
  const params = useSearchParams();
  const router = useRouter();
  const tz = useTimezone();
  const { meta } = useSession();
  const list = useApi<ChannelList>("/channels");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ tone: "ok" | "error" | "warn" | "info"; text: string } | null>(null);
  const [disconnect, setDisconnect] = useState<Channel | null>(null);
  const result = params.get("result");
  const reason = params.get("reason") || "";
  const resumed = Number(params.get("resumed") || 0);

  async function startAuth(path: string, key: string) {
    setBusy(key);
    setMsg(null);
    try {
      const r = await api<{ authorization_url: string }>(path, { method: "POST" });
      window.location.assign(r.authorization_url);
    } catch (e) {
      setMsg({ tone: "error", text: e instanceof ApiError && e.code === "integration_unavailable" ? "YouTube isn't configured on this server yet (missing Google OAuth settings)." : errorText(e) });
      setBusy("");
    }
  }

  const l = list.data;
  return (
    <>
      <PageHead
        eyebrow="Account"
        title="YouTube channels"
        actions={
          <button className="btn primary" type="button" disabled={!!busy || (l ? !l.oauth_configured : true)} onClick={() => startAuth("/channels/youtube/connect", "connect")}>
            <Plug size={16} aria-hidden="true" /> {busy === "connect" ? "Opening consent…" : "Connect a channel"}
          </button>
        }
      >
        Connect the channel uploads should go to. You can connect more than one and choose per schedule.
      </PageHead>
      {result && (
        <Notice tone={result === "connected" ? "ok" : "warn"} title={result === "connected" ? "Connected" : "Not connected"}>
          {REASONS[reason] || (result === "connected" ? REASONS.connected : "The connection didn't complete. Try again.")}
          {resumed > 0 && ` ${resumed} paused schedule(s) were resumed.`}{" "}
          <button className="btn ghost sm" type="button" onClick={() => router.replace("/channels")}>
            Dismiss
          </button>
        </Notice>
      )}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {list.loading && !l ? (
        <LoadingPage label="Loading channels" />
      ) : !l ? (
        <Notice tone="error" title="Couldn't load channels">{list.error}</Notice>
      ) : (
        <>
          {l.notes.map((n) => (
            <div key={n} className={meta?.simulated ? "sim-banner" : "notice info"} role="note">
              {n}
            </div>
          ))}
          {!l.oauth_configured && <Notice tone="warn" title="Google OAuth not configured">Set the P4_GOOGLE_* variables on the server to enable connecting.</Notice>}
          {!l.items.length ? (
            <Empty title="No channel connected" icon={<Plug size={28} color="var(--teal)" aria-hidden="true" />}>
              Connecting opens {meta?.simulated ? "a simulated consent screen" : "Google's consent screen"}. Nothing is published by connecting.
            </Empty>
          ) : (
            <div className="grid cols-2">
              {l.items.map((c) => (
                <Panel
                  key={c.id}
                  title={
                    <span className="row" style={{ gap: 8 }}>
                      {c.channel_title} {c.simulated && <SimBadge />}
                    </span>
                  }
                  description={c.channel_handle || c.channel_id}
                >
                  <div className="stack">
                    <div className="row">
                      <span className={`badge ${c.status === "active" ? "ok" : "amber"}`}>{c.status === "active" ? "Connected" : "Reconnect needed"}</span>
                      <span className="faint">{c.active_schedules} active schedule(s)</span>
                    </div>
                    <dl className="dl">
                      <dt>Last verified</dt>
                      <dd>{dateTime(c.last_verified_at, tz)}</dd>
                      <dt>Connected</dt>
                      <dd>{dateTime(c.created_at, tz)}</dd>
                      {c.last_error_code && (
                        <>
                          <dt>Last problem</dt>
                          <dd className="mono">{c.last_error_code}</dd>
                        </>
                      )}
                    </dl>
                    {c.status !== "active" && <Notice tone="warn">Access was revoked or expired. Reconnect the same channel to resume paused uploads.</Notice>}
                    <div className="btn-row">
                      <button
                        className="btn sm"
                        type="button"
                        disabled={!!busy}
                        onClick={async () => {
                          setBusy(`verify-${c.id}`);
                          setMsg(null);
                          try {
                            const r = await api<{ ok: boolean; reason?: string }>(`/channels/${c.id}/verify`, { method: "POST" });
                            setMsg(r.ok ? { tone: "ok", text: `${c.channel_title}: access works and still points at the same channel.` } : { tone: "warn", text: `${c.channel_title}: check failed (${r.reason}). Reconnect the channel.` });
                            await list.reload();
                          } catch (e) {
                            setMsg({ tone: "error", text: errorText(e) });
                          } finally {
                            setBusy("");
                          }
                        }}
                      >
                        <ShieldCheck size={14} aria-hidden="true" /> {busy === `verify-${c.id}` ? "Checking…" : "Check access"}
                      </button>
                      <button className={`btn sm${c.status !== "active" ? " primary" : ""}`} type="button" disabled={!!busy} onClick={() => startAuth(`/channels/${c.id}/reconnect`, `re-${c.id}`)}>
                        <RefreshCw size={14} aria-hidden="true" /> Reconnect
                      </button>
                      <button className="btn danger sm" type="button" onClick={() => setDisconnect(c)}>
                        <Unplug size={14} aria-hidden="true" /> Disconnect
                      </button>
                      {c.simulated && c.status === "active" && (
                        <button
                          className="btn ghost sm"
                          type="button"
                          title="Demo only: behave as if the user revoked access in their Google account"
                          onClick={async () => {
                            try {
                              await api(`/channels/${c.id}/simulate-revoke`, { method: "POST" });
                              setMsg({ tone: "info", text: "Simulated: access revoked. The next upload attempt will pause with “Needs reconnect”." });
                            } catch (e) {
                              setMsg({ tone: "error", text: errorText(e) });
                            }
                          }}
                        >
                          Simulate revoked access
                        </button>
                      )}
                    </div>
                  </div>
                </Panel>
              ))}
            </div>
          )}
          <Panel title="What this app can do with your channel" flat>
            {l.scopes.map((s) => (
              <div key={s.scope} className="stack tight">
                <code>{s.scope}</code>
                <p className="muted" style={{ margin: 0 }}>{s.explanation}</p>
              </div>
            ))}
            <p className="faint" style={{ margin: "10px 0 0" }}>
              Tokens are encrypted at rest and never shown in the browser. You can also remove access from your Google account&apos;s security settings at any
              time. See <Link href="/help#privacy">privacy &amp; data</Link>.
            </p>
          </Panel>
        </>
      )}
      {disconnect && (
        <ImpactDialog
          channel={disconnect}
          onClose={() => setDisconnect(null)}
          onDone={(text) => {
            setDisconnect(null);
            setMsg({ tone: "ok", text });
            void list.reload();
          }}
        />
      )}
    </>
  );
}

export default function ChannelsPage() {
  return (
    <Suspense fallback={<LoadingPage label="Loading channels" />}>
      <ChannelsView />
    </Suspense>
  );
}
