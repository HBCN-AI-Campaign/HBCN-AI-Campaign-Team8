"""Validate a provisioned decision release offline; never probes model services."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.business_review.decision_service import configured_decision, load_release


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--release',type=Path)
    args=parser.parse_args()
    try:provider=load_release(args.release) if args.release else configured_decision()
    except Exception:
        print(json.dumps({'status':'invalid_release','network_called':False}))
        return 2
    certificate=provider.certificate
    if certificate is None:
        print(json.dumps({'status':'unavailable','network_called':False,'accepted_model_quality':False}))
        return 2
    print(json.dumps(dict(status='release_files_validated',model_version=certificate.model_version,
        rules=sorted(certificate.approved_rule_ids),supported_classes=sorted(provider.supported_classes),
        report_accepted_precision=certificate.accepted_precision,
        independent_evaluation_families=certificate.independent_sample_families,
        release_sha256=provider.fingerprint,network_called=False,
        runtime_and_business_joint_acceptance=False),ensure_ascii=False))
    return 0


if __name__=='__main__':sys.exit(main())
