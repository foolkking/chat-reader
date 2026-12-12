import type { OfflineConversationRecord } from "./offline-db";
import type { OfflineCatalogConversation, OfflineCatalogResponse } from "./types";

export type InventoryView = "copies" | "download" | "storage";
export type InventoryOrder = "recent" | "title" | "downloaded" | "size" | "files";
export type CopySize = { records: number; files: number; available: number; total: number; missing: number };
export type CopySelection = { id: string; downloadedAt: string | null; revision: number | null };
export type InventoryRow = {
  id: string;
  title: string;
  project: string | null;
  projectName: string | null;
  copy?: OfflineConversationRecord;
  remote?: OfflineCatalogConversation;
  updated: boolean;
};

/** A project on this device may predate a move on the server. Never infer
 * membership of a local removal from the current online project. */
export function inventoryRows(copies: OfflineConversationRecord[], catalog: OfflineCatalogResponse | undefined, available: boolean): InventoryRow[] {
  const local = new Set(copies.map(item => item.id));
  const remote = new Map(catalog?.conversations.map(item => [item.id, item]));
  if (available) return (catalog?.conversations ?? []).filter(item => !local.has(item.id)).map(item => ({
    id: item.id, title: item.display_title, project: item.project_id, projectName: item.project_name,
    remote: item, updated: false,
  }));
  return copies.map(copy => {
    const item = remote.get(copy.id);
    return { id: copy.id, title: copy.display_title, project: copy.project_id, projectName: copy.project_name,
      copy, remote: item, updated: !!item && item.revision !== copy.offline_revision };
  });
}

export function filterInventory(rows: InventoryRow[], query: string, project: string, order: InventoryOrder,
  filter: string, sizes: Map<string, CopySize> | null, pending: Set<string>) {
  const text = query.trim().toLowerCase();
  const result = rows.filter(row => {
    if (project && project !== (row.project ?? "-")) return false;
    if (text && ![row.title, row.projectName, row.remote?.display_title].some(value => value?.toLowerCase().includes(text))) return false;
    if (filter === "updates") return row.updated;
    if (filter === "pending") return pending.has(row.id);
    if (filter === "cached") return !!sizes?.get(row.id)?.available;
    if (filter === "missing") return !!sizes?.get(row.id)?.missing;
    return true;
  });
  const bytes = (row: InventoryRow) => {
    const size = sizes?.get(row.id);
    if (row.copy) return size ? size.files + (order === "files" ? 0 : size.records) : 0;
    return row.remote?.estimated_bytes ?? 0;
  };
  const time = (row: InventoryRow) => Date.parse((order === "recent" ? row.copy?.last_read_at : null)
    ?? row.copy?.downloaded_at ?? row.remote?.updated_at ?? "") || 0;
  return result.sort((a, b) => {
    if (order === "title") return a.title.localeCompare(b.title);
    if (order === "size" || order === "files") return bytes(b) - bytes(a);
    return time(b) - time(a);
  });
}

export function inventoryBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KiB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GiB`;
}
