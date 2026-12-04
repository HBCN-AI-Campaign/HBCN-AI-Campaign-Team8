import type {CaseReviewProjection} from '@hsbc/contracts/case-review-status';
import type {ChecklistRow} from '@hsbc/contracts/review-checklist';
import type {PoolClient} from 'pg';
import type {DB} from '../../infrastructure/database/client.js';
import type {Actor} from '../identity/types.js';
import {caseExtractedParties} from './extracted-parties.js';
import {reviewedPartyNames} from './reviewed-parties.js';

export type ReviewedFieldsReader<D extends DB = PoolClient> = (db: D, actor: Actor, caseId: string) => Promise<ChecklistRow[]>;
export interface PartyCaseRow {id: string; configuration_release_id: string | null; current_round_id: string | null; review_rounds_enabled: boolean; closed_at?: unknown}
type PartyProjection = Pick<CaseReviewProjection, 'guaranteeTypes' | 'borrowers' | 'guarantors' | 'partySources'>;
type Role = 'borrowers' | 'guarantors';

function fill(projection: PartyProjection, names: Record<Role, string[]>, source: 'reviewed' | 'extracted') {
  for (const role of ['borrowers', 'guarantors'] as const) {
    if (!projection[role].length && names[role].length) {
      projection[role] = names[role];
      projection.partySources = {...projection.partySources, [role]: source};
    }
  }
}
const missing = (projection: PartyProjection) => !projection.borrowers.length || !projection.guarantors.length;

/** Field conclusions frozen in the current round's ready, current review run.
 * The run already stores them, so the list reads names without rebuilding the checklist. */
export async function runFieldReviews(db: DB, row: PartyCaseRow): Promise<ChecklistRow[]> {
  if (!row.current_round_id) return [];
  const stored = (await db.query(`SELECT r.snapshot->'fieldReviews' AS rows FROM business.review_rounds q JOIN business.review_runs r ON r.id=q.run_id
    WHERE q.id=$1 AND q.case_id=$2 AND r.state='ready' AND r.validity='current'`, [row.current_round_id, row.id])).rows[0]?.rows;
  return Array.isArray(stored) ? stored as ChecklistRow[] : [];
}

/** Fills missing display names in place: the live checklist when a field review
 * was saved, then the current run's stored conclusions, then extracted
 * candidates. Call only after the actor's evidence:read check. */
export async function fillCaseParties<D extends DB>(db: D, actor: Actor, row: PartyCaseRow, projection: PartyProjection, reviewedFields?: ReviewedFieldsReader<D>) {
  if (projection.guaranteeTypes.includes('corporate_guarantee')) {
    if (missing(projection) && reviewedFields) fill(projection, reviewedPartyNames(await reviewedFields(db, actor, row.id)), 'reviewed');
    if (missing(projection)) fill(projection, reviewedPartyNames(await runFieldReviews(db, row)), 'reviewed');
  }
  if (missing(projection)) fill(projection, await caseExtractedParties(db, row), 'extracted');
  return projection;
}
