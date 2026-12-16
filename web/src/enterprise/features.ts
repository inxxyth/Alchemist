export const ENTERPRISE_FEATURE_FLAGS = {
  today: "enterprise.today.v1",
  askWork: "enterprise.ask_work.v1",
  investigationCanvas: "enterprise.investigation_canvas.v1",
  skills: "enterprise.skills.v1",
} as const;

export type EnterpriseFeatureKey = keyof typeof ENTERPRISE_FEATURE_FLAGS;

export const DEFAULT_ENTERPRISE_FLAGS: Record<string, boolean> = {
  [ENTERPRISE_FEATURE_FLAGS.today]: false,
  [ENTERPRISE_FEATURE_FLAGS.askWork]: false,
  [ENTERPRISE_FEATURE_FLAGS.investigationCanvas]: false,
  [ENTERPRISE_FEATURE_FLAGS.skills]: false,
};

export function isEnterpriseFeatureEnabled(
  flags: Record<string, boolean>,
  key: EnterpriseFeatureKey,
): boolean {
  return flags[ENTERPRISE_FEATURE_FLAGS[key]] === true;
}
