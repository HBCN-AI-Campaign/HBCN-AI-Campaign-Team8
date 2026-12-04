import React from 'react';
import type {Material} from '../materials/types.ts';
import {materialContentPath} from '../materials/navigation.ts';
import './original-pdf-reader.css';

/** Reads the stored version through the existing authenticated material endpoint.
 * No parse revision, extracted fields or processing request is needed. */
export function OriginalPdfReader({caseId, material}: {caseId: string; material: Material}) {
  return <section className="review-original-pdf" aria-label="PDF原件">
    <iframe title={`PDF原件：${material.filename}`} src={materialContentPath(caseId, material.id)}/>
    <p className="muted">当前显示已保存的PDF原件，尚无解析字段。若浏览器未显示PDF，请使用上方“下载原件”。</p>
  </section>;
}
