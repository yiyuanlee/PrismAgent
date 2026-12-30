const STORAGE_KEY = "prism_desktop_notifications_enabled";
const SOUND_KEY = "prism_desktop_notifications_sound";

export function isNotificationsEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(STORAGE_KEY) === "1";
}

export function setNotificationsEnabled(enabled: boolean): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(STORAGE_KEY, enabled ? "1" : "0");
}

export function isNotificationSoundEnabled(): boolean {
  if (typeof window === "undefined") return true;
  const v = window.localStorage.getItem(SOUND_KEY);
  return v === null ? true : v === "1";
}

export function setNotificationSoundEnabled(enabled: boolean): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(SOUND_KEY, enabled ? "1" : "0");
}

export function getNotificationPermission(): NotificationPermission | "unsupported" {
  if (typeof window === "undefined" || typeof Notification === "undefined") {
    return "unsupported";
  }
  return Notification.permission;
}

export async function requestNotificationPermission(): Promise<
  NotificationPermission | "unsupported"
> {
  if (typeof window === "undefined" || typeof Notification === "undefined") {
    return "unsupported";
  }
  if (Notification.permission === "granted") {
    return "granted";
  }
  return Notification.requestPermission();
}

function playSubtleChime(kind: "approval" | "done" | "error"): void {
  if (typeof window === "undefined" || !isNotificationSoundEnabled()) return;
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    const now = ctx.currentTime;
    const freq = kind === "approval" ? 587.33 : kind === "error" ? 329.63 : 523.25;
    osc.frequency.setValueAtTime(freq, now);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.05, now + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.28);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.3);
    window.setTimeout(() => {
      void ctx.close();
    }, 400);
  } catch {
    // Ignore audio context restrictions
  }
}

export function notifyDesktopEvent(params: {
  kind: "approval" | "done" | "error";
  title: string;
  body: string;
  force?: boolean;
  onClick?: () => void;
}): void {
  if (typeof window === "undefined") return;
  if (!params.force && !isNotificationsEnabled()) return;
  // Notify when tab is hidden, or always when approval is required / forced test
  const shouldNotify =
    params.force || params.kind === "approval" || document.visibilityState === "hidden";
  if (!shouldNotify) return;

  playSubtleChime(params.kind);

  if (typeof Notification !== "undefined" && Notification.permission === "granted") {
    try {
      const n = new Notification(params.title, {
        body: params.body,
        tag: `prism-${params.kind}`,
      });
      n.onclick = () => {
        window.focus();
        params.onClick?.();
        n.close();
      };
    } catch {
      // Ignore browser notification errors
    }
  }
}
