"use client";

import type { CheckResult, TestResults } from "../types";

export interface PhaseResult {
  phase: string;
}

const SELF_DESTRUCT_FUNCTIONS = [
  "setTimezone",
  "setScreenDimensions",
  "setScreenColorDepth",
  "setNavigatorPlatform",
  "setNavigatorOscpu",
  "setNavigatorHardwareConcurrency",
  "setNavigatorAppVersion",
  "setNavigatorUserAgent",
  "setWebGLVendor",
  "setWebGLRenderer",
  "setFontList",
  "setSpeechVoices",
  "setWebRTCIPv4",
  "setWebRTCIPv6",
];

function runSelfDestructChecks(): Record<string, CheckResult> {
  const results: Record<string, CheckResult> = {};
  for (const fn of SELF_DESTRUCT_FUNCTIONS) {
    const destroyed = typeof (window as any)[fn] === "undefined";
    results[fn] = {
      passed: destroyed,
      detail: destroyed
        ? `${fn} deleted from window after init`
        : `${fn} still present on window — self-destruct failed`,
    };
  }
  return results;
}

export async function runAllChecks(
  onPhaseComplete?: (phase: PhaseResult) => void
): Promise<TestResults> {
  // Phase 1: Collect environment profile snapshot
  const { collectProfileData, checkWebRTC } = await import("./collectors");
  const profileData = await collectProfileData();
  onPhaseComplete?.({ phase: "profileData" });

  // Phase 2: Core checks
  const { runCoreChecks } = await import("./core");
  const core = await runCoreChecks();
  onPhaseComplete?.({ phase: "core" });

  // Phase 3: Extended checks
  const { runExtendedChecks } = await import("./extended");
  const extended = await runExtendedChecks();
  onPhaseComplete?.({ phase: "extended" });

  // Phase 4: Worker consistency checks
  const { runWorkerChecks } = await import("./workers");
  const workers = await runWorkerChecks();
  onPhaseComplete?.({ phase: "workers" });

  // Phase 5: WebRTC configuration check
  const webrtc = await checkWebRTC();
  onPhaseComplete?.({ phase: "webrtc" });

  // Phase 6: Stability - collect profile snapshot again and compare
  const secondPass = await collectProfileData();
  const diffs: string[] = [];
  if (profileData.canvas.hash !== secondPass.canvas.hash) diffs.push("canvas");
  if (profileData.audio.hash !== secondPass.audio.hash) diffs.push("audio");
  if (profileData.fonts.hash !== secondPass.fonts.hash) diffs.push("fonts");
  if (profileData.clientRects.hash !== secondPass.clientRects.hash) diffs.push("clientRects");
  // Only compare speechVoices if both collections returned voices.
  if (profileData.speechVoices.count > 0 && secondPass.speechVoices.count > 0 &&
      profileData.speechVoices.hash !== secondPass.speechVoices.hash) diffs.push("speechVoices");
  const stable = diffs.length === 0;
  const detail = stable
    ? "All profile metrics stable across two collections"
    : `Unstable: ${diffs.join(", ")} changed between collections`;
  onPhaseComplete?.({ phase: "stability" });

  // Phase 7: Self-destruct — verify init script functions deleted themselves from window
  const selfDestruct = runSelfDestructChecks();
  onPhaseComplete?.({ phase: "selfDestruct" });

  return {
    profileData,
    core,
    extended,
    workers,
    webrtc,
    stability: { secondPass, stable, detail },
    selfDestruct,
  };
}
