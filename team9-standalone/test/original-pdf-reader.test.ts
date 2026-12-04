import test from 'node:test';
import {build} from 'esbuild';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {execFileSync} from 'node:child_process';

test('stored PDF remains readable without a parse revision or configuration', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'original-pdf-reader-'));
  try {
    const outfile = join(directory, 'reader.cjs');
    await build({
      stdin: {resolveDir: process.cwd(), loader: 'tsx', contents: String.raw`
        import assert from 'node:assert/strict';
        import React from 'react';
        import {renderToStaticMarkup} from 'react-dom/server';
        import {QueryClient, QueryClientProvider} from '@tanstack/react-query';
        import {MemoryRouter} from 'react-router';
        import {Review} from './apps/web/src/pages/review.tsx';
        const item = {id:'case-a',revision:1,allowed_actions:['case:read']};
        const material = {id:'document-a',filename:'授信函.pdf',format:'pdf',parseStatus:'configuration_required',
          ossVersionId:'stored-version',createdAt:'2026-12-03T00:00:00Z',allowed_actions:['evidence:read']};
        for (const status of ['configuration_required', 'failed', 'pending']) {
          const client = new QueryClient({defaultOptions:{queries:{retry:false,gcTime:Infinity}}});
          client.setQueryData(['system-capabilities'], {documentReader:true,parsing:true});
          client.setQueryData(['materials','case-a','current'], {items:[material]});
          client.setQueryData(['document-processing','case-a','document-a'], {status,history:[],allowed_actions:[]});
          const html = renderToStaticMarkup(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/cases/case-a/review?mode=reader&document=document-a']}><Review item={item}/></MemoryRouter></QueryClientProvider>);
          assert.match(html, /<iframe[^>]+src="\/guarantee\/api\/cases\/case-a\/materials\/document-a\/content"/);
          assert.match(html, /尚无解析字段/);
          assert.doesNotMatch(html, /<table/);
          if (status==='configuration_required') assert.match(html, /材料解析等待审核配置/);
          client.clear();
        }
        console.log('configuration_required, failed, pending: stored PDF mounted; fields absent');
      `},
      outfile, bundle:true, platform:'node', format:'cjs', loader:{'.css':'empty'},
      define:{'import.meta.env.BASE_URL':'"/guarantee/"', 'import.meta.env.DEV':'false'},
      logLevel:'silent',
    });
    execFileSync(process.execPath,[outfile],{stdio:'pipe'});
  } finally {
    await rm(directory,{recursive:true,force:true});
  }
});
