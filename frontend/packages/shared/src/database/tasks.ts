// Typed databases: a Tasks database is marked with
// collection.format.app_config_uri = "litpage://tasks_collection" and maps roles to property ids in
// collection.format.app_uri_map {"litpage://tasks/status_property": pid, …}; a Sprints database uses
// "litpage://sprints_collection". Sprint state lives in collection.format.sprint_settings.
import type { CollectionRecord, PropertySchema } from '../records.ts';
import { findStatusGroup } from './schema.ts';

export const TASKS_COLLECTION_URI = 'litpage://tasks_collection';
export const SPRINTS_COLLECTION_URI = 'litpage://sprints_collection';

export const TASK_ROLES = {
  status: 'litpage://tasks/status_property',
  assignee: 'litpage://tasks/assign_property',
  due: 'litpage://tasks/due_date_property',
  subTask: 'litpage://tasks/sub_task_relation',
  parentTask: 'litpage://tasks/parent_task_relation',
  blocking: 'litpage://tasks/task_blocking_relation',
  blockedBy: 'litpage://tasks/task_blocked_by_relation',
  sprint: 'litpage://tasks/task_sprint_relation',
} as const;

export const SPRINT_ROLES = {
  status: 'litpage://sprints/sprint_status_property',
  dates: 'litpage://sprints/dates_property',
  tasks: 'litpage://sprints/sprint_task_relation',
  id: 'litpage://sprints/unique_id_property',
  total: 'litpage://sprints/total_tasks_property',
  completed: 'litpage://sprints/completed_tasks_property',
} as const;

type FormatHolder = { format?: Record<string, unknown>; schema?: Record<string, PropertySchema> } | undefined;

export function isTaskDatabase(c: FormatHolder): boolean {
  return c?.format?.app_config_uri === TASKS_COLLECTION_URI;
}

export function isSprintsDatabase(c: FormatHolder): boolean {
  return c?.format?.app_config_uri === SPRINTS_COLLECTION_URI;
}

/** Property id playing `role` in a typed database (only when it still exists). */
export function rolePropertyOf(c: FormatHolder, role: string): string | undefined {
  const pid = (c?.format?.app_uri_map as Record<string, string> | undefined)?.[role];
  return pid && c?.schema?.[pid] ? pid : undefined;
}

export interface TaskDatabaseInfo {
  status?: string;
  assignee?: string;
  due?: string;
  sprint?: string;
}

export function taskDatabaseInfo(c: FormatHolder): TaskDatabaseInfo | null {
  if (!isTaskDatabase(c)) return null;
  return { status: rolePropertyOf(c, TASK_ROLES.status), assignee: rolePropertyOf(c, TASK_ROLES.assignee), due: rolePropertyOf(c, TASK_ROLES.due), sprint: rolePropertyOf(c, TASK_ROLES.sprint) };
}

// ------------------------------------------------------------------ sprints

/** Sprint status roles (internal keys; the option names stored in a Sprints database are SPRINT_STATUS_NAMES). */
export const SPRINT_STATUSES = ['Current', 'Next', 'Last', 'Past', 'Future'] as const;
export type SprintStatus = (typeof SPRINT_STATUSES)[number];

/** "Sprint status" option names of a new Sprints database. Databases made before the translation use the English role names. */
export const SPRINT_STATUS_NAMES: Record<SprintStatus, string> = { Current: '현재', Next: '다음', Last: '지난', Past: '이전', Future: '예정' };

/** The role of a "Sprint status" option name (English or Korean). */
export function sprintStatusRole(name: string | undefined): SprintStatus | null {
  const v = String(name ?? '').trim().toLowerCase();
  if (!v) return null;
  return SPRINT_STATUSES.find((s) => s.toLowerCase() === v || SPRINT_STATUS_NAMES[s] === v) ?? null;
}

/** Option name to write for a sprint status role: the database's own option (old English or new Korean), else the Korean name. */
export function sprintStatusName(statusProp: PropertySchema | undefined, role: SprintStatus): string {
  const opt = statusProp?.options?.find((o) => sprintStatusRole(o.value) === role);
  return opt?.value ?? SPRINT_STATUS_NAMES[role];
}

export interface SprintSettings {
  /** Sprints database (data source) linked to this Tasks database */
  sprints_collection_id?: string;
  /** sprint board page */
  board_block_id?: string;
  /** weeks per sprint (1…8) */
  duration_weeks: number;
  /** 0 = Sunday … 6 = Saturday */
  start_day: number;
  incomplete_tasks: 'next_sprint' | 'backlog' | 'current_sprint';
  automated: boolean;
}

export const DEFAULT_SPRINT_SETTINGS: SprintSettings = { duration_weeks: 2, start_day: 1, incomplete_tasks: 'next_sprint', automated: false };

export function sprintSettingsOf(c: FormatHolder): SprintSettings | null {
  const s = c?.format?.sprint_settings as Partial<SprintSettings> | undefined;
  if (!s?.sprints_collection_id) return null;
  return { ...DEFAULT_SPRINT_SETTINGS, ...s };
}

/** Tasks whose status is in the complete group ("완료", or "Complete" in older data) count as done (sprint summary / incomplete tasks). */
export function isCompleteStatus(prop: PropertySchema | undefined, value: string | undefined): boolean {
  if (!prop || !value) return false;
  if (prop.type === 'checkbox') return value === 'Yes';
  const opt = prop.options?.find((o) => o.value.toLowerCase() === value.toLowerCase());
  const complete = findStatusGroup((prop.groups ?? []) as { name: string; optionIds?: string[] }[], 'complete');
  return !!opt && !!complete?.optionIds?.includes(opt.id);
}

export type { CollectionRecord };
