// Labels and colours for server values, shared so a thing has the same name on every page.

/** Activity tags a readiness limit can switch off. */
const TAGS = { jump: "Jumping", sprint: "Sprinting", cut: "Cutting", high_intensity: "High-intensity work", training: "Training",
  activation: "Activation", skill_low: "Shooting", pressure: "Pressure drills" };
export const tagName = (tag) => TAGS[tag] ?? tag.replaceAll("_", " ");

/** Readiness bands and their colour tokens. */
export const BAND_TONE = { ready: "ready", modified: "modified", protect: "protect", unconfirmed: "unconfirmed" };

/** Data confidence levels. */
export const CONFIDENCE_TONE = { High: "ready", Moderate: "modified", Low: "unconfirmed" };

/** How a source's readings were collected (label, icon). */
export const SOURCE_KIND = {
  device_verified: ["Device-verified", "cpu"], manually_reported: ["Manually reported", "edit"], test_verified: ["Verified by a tester", "check"],
  imported: ["Imported", "calendar"], calculated: ["Calculated", "pulse"],
};

export const DEVICE = { pressure_wearable: "Pressure insoles", camera_biomechanics: "Camera analysis", skill_tracking: "Shot tracker", training_plan: "Team planning system" };

/** Re-test verdict on a training block (label, tone). */
export const VERDICT = { improved: ["Clear improvement", "ready"], no_clear_change: ["No clear change", "modified"], declined: ["Clear decline", "protect"],
  inconclusive: ["Not enough evidence", "unknown"] };

/** Block decisions, worded as a choice and as a past decision. */
export const DECISION = { continue: "Continue", progress: "Move up a level", modify: "Change the block", retire: "Stop the block" };
export const DECIDED = { continue: "Kept going", progress: "Moved up a level", modify: "Changed the block", retire: "Stopped the block" };

/** Fixed colour per coach. Accepts a coach id or name. */
export const coachColor = (coaches, key) => `var(--coach-${coaches.find((c) => c.id === key || c.name === key)?.color ?? 1})`;
