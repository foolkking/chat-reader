import { ApiRequestError, fetchJson, jsonRequest } from "./api-request";
import type {
  SkillCategory,
  SkillLocale,
  SkillRead,
  SkillDetail,
  SkillResolve,
} from "./types";

export async function getSkills(input: { category?: SkillCategory; locale?: SkillLocale } = {}, signal?: AbortSignal): Promise<SkillRead[]> {
  const params = new URLSearchParams();
  if (input.category) params.set("category", input.category);
  if (input.locale) params.set("locale", input.locale);
  const query = params.toString();
  return fetchJson<SkillRead[]>(`/api/skills${query ? `?${query}` : ""}`, { signal: skillRequestSignal(signal) });
}

export async function getSkill(skillId: string, signal?: AbortSignal): Promise<SkillDetail> {
  return fetchJson<SkillDetail>(`/api/skills/${skillId}`, { signal: skillRequestSignal(signal) });
}

export async function getSkillContent(skillId: string): Promise<string> {
  const response = await fetch(`/api/skills/${skillId}/content`, { credentials: "include" });
  if (!response.ok) throw new ApiRequestError(`Skill content request failed (${response.status}).`, response.status, `/api/skills/${skillId}/content`);
  return response.text();
}

export async function createSkill(input: { category: SkillCategory; locale?: SkillLocale; name: string; file: File }): Promise<SkillRead> {
  const body = new FormData();
  body.append("category", input.category); if (input.locale) body.append("locale", input.locale); body.append("name", input.name); body.append("file", input.file, input.file.name);
  return fetchJson<SkillRead>("/api/skills", { method: "POST", body });
}

export async function updateSkill(skillId: string, input: { name?: string; status?: "ACTIVE" | "DISABLED" }): Promise<SkillRead> {
  return fetchJson<SkillRead>(`/api/skills/${skillId}`, jsonRequest("PATCH", input));
}

export type SkillBundleRevision = { revision: number; digest: string; source_kind: string; byte_size: number; created_at: string; is_current: boolean };
export type SkillBundleMember = { path: string; sha256: string; byte_size: number };

export function getSkillRevisions(skillId: string, offset = 0, system = false, signal?: AbortSignal): Promise<SkillBundleRevision[]> {
  return fetchJson(`${system ? "/api/admin/system-skills" : "/api/skills"}/${skillId}/revisions?offset=${offset}&limit=50`, { signal: skillRequestSignal(signal) });
}

export function getSkillMembers(skillId: string, revision: number, system = false): Promise<SkillBundleMember[]> {
  return fetchJson(`${system ? "/api/admin/system-skills" : "/api/skills"}/${skillId}/revisions/${revision}/members`);
}

export async function replaceSkillBundle(skillId: string, baseRevision: number, file: File, system = false): Promise<SkillRead | import("./admin-client").SystemSkill> {
  const body = new FormData();
  body.append("base_revision", String(baseRevision)); body.append("file", file, file.name);
  return fetchJson(`${system ? "/api/admin/system-skills" : "/api/skills"}/${skillId}/revisions`, { method: "POST", body, signal: AbortSignal.timeout(60_000) });
}

function skillRequestSignal(signal?: AbortSignal): AbortSignal {
  return signal ? AbortSignal.any([signal, AbortSignal.timeout(20_000)]) : AbortSignal.timeout(20_000);
}

export async function deleteSkill(skillId: string): Promise<void> {
  await fetchJson<void>(`/api/skills/${skillId}`, { method: "DELETE" });
}

export async function setSkillSelection(input: { category: SkillCategory; locale?: SkillLocale; skill_id: string | null }): Promise<void> {
  await fetchJson<void>("/api/skills/selections", jsonRequest("PUT", input));
}

export async function resolveSkill(category: SkillCategory, locale: SkillLocale): Promise<SkillResolve> {
  return fetchJson<SkillResolve>(`/api/skills/resolve?category=${encodeURIComponent(category)}&locale=${encodeURIComponent(locale)}`);
}
