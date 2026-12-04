-- Case assistant evidence collaboration (off unless P4_CASE_ASSISTANT_EVIDENCE_ENABLED=true).
-- A turn about the open file may carry one read-only document delegation. The worker hands an evidence
-- task to the document evidence agent over A2A; that agent calls the document MCP tools with the delegation.
-- The trace keeps only steps, states, durations and counts: never file text, prompts or model output.

CREATE TABLE business.case_assistant_evidence_grants (
 turn_id uuid PRIMARY KEY REFERENCES business.case_assistant_turns(id),
 delegation_id uuid NOT NULL UNIQUE REFERENCES business.document_tool_delegations(id) ON DELETE CASCADE,
 document_id uuid NOT NULL,parse_revision uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE business.case_assistant_turn_events (
 turn_id uuid NOT NULL REFERENCES business.case_assistant_turns(id),seq integer NOT NULL CHECK(seq>0),
 step text NOT NULL CHECK(step IN ('accept','privacy','model','evidence')),
 status text NOT NULL CHECK(status IN ('running','completed','failed','skipped')),
 body jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(turn_id,seq),UNIQUE(turn_id,step,status)
);
CREATE FUNCTION business.protect_case_assistant_turn_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'case_assistant_record_immutable'; END $$;
CREATE TRIGGER immutable_case_assistant_turn_event BEFORE UPDATE OR DELETE ON business.case_assistant_turn_events
 FOR EACH ROW EXECUTE FUNCTION business.protect_case_assistant_turn_event();

-- Protocol task of the document evidence agent, one per turn. Message history and query text are not stored.
CREATE TABLE business.case_assistant_evidence_tasks (
 id text PRIMARY KEY CHECK(length(id) BETWEEN 1 AND 200),
 turn_id uuid NOT NULL UNIQUE REFERENCES business.case_assistant_turns(id),context_id text NOT NULL CHECK(length(context_id) BETWEEN 1 AND 200),
 state text NOT NULL CHECK(length(state) BETWEEN 1 AND 64),task jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now()
);

-- Runtime roles never write delegations directly. The API may mint exactly one per pending chat turn,
-- read-only, limited to one file of the turn's case, bound to the sender and the frozen case revision.
CREATE FUNCTION business.mint_case_assistant_evidence_grant(target_turn uuid,target_document uuid,target_parse uuid,service text,ttl_seconds integer)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
 t record;
 delegation uuid:=gen_random_uuid();
BEGIN
 IF service IS NULL OR service !~ '^[a-z][a-z0-9-]{2,63}$' OR ttl_seconds IS NULL OR ttl_seconds NOT BETWEEN 60 AND 900 THEN
  RAISE EXCEPTION 'evidence_grant_invalid';
 END IF;
 SELECT id,case_id,account_id,person_id,auth_version,case_revision,mode,state,created_at INTO t
  FROM business.case_assistant_turns WHERE id=target_turn FOR UPDATE;
 IF NOT FOUND OR t.state<>'pending' OR t.mode<>'chat' OR t.created_at<now()-interval '1 minute' THEN
  RAISE EXCEPTION 'evidence_grant_invalid';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM business.document_versions WHERE id=target_document AND case_id=t.case_id)
  OR NOT EXISTS(SELECT 1 FROM business.document_jobs WHERE id=target_parse AND case_id=t.case_id AND document_version_id=target_document AND kind='parse_document') THEN
  RAISE EXCEPTION 'evidence_grant_invalid';
 END IF;
 INSERT INTO business.document_tool_delegations(id,service_id,account_id,person_id,auth_version,case_id,case_revision,actions,document_ids,expires_at)
  VALUES(delegation,service,t.account_id,t.person_id,t.auth_version,t.case_id,t.case_revision,
   ARRAY['search_evidence','get_evidence']::text[],ARRAY[target_document]::uuid[],now()+make_interval(secs=>ttl_seconds));
 INSERT INTO business.case_assistant_evidence_grants(turn_id,delegation_id,document_id,parse_revision)
  VALUES(target_turn,delegation,target_document,target_parse);
 RETURN delegation;
END $$;

REVOKE ALL ON business.case_assistant_evidence_grants,business.case_assistant_turn_events,business.case_assistant_evidence_tasks
 FROM PUBLIC,hsbc_p1_api,hsbc_p1_worker,hsbc_p1_checkpoint;
REVOKE ALL ON FUNCTION business.mint_case_assistant_evidence_grant(uuid,uuid,uuid,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION business.mint_case_assistant_evidence_grant(uuid,uuid,uuid,text,integer) TO hsbc_p1_api;
GRANT SELECT ON business.case_assistant_evidence_grants TO hsbc_p1_api,hsbc_p1_worker;
GRANT SELECT ON business.case_assistant_turn_events TO hsbc_p1_api;
GRANT SELECT,INSERT ON business.case_assistant_turn_events TO hsbc_p1_worker;
GRANT SELECT,INSERT,UPDATE ON business.case_assistant_evidence_tasks TO hsbc_p1_api;
