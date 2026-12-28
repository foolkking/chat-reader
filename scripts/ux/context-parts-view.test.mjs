import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(new URL('../../apps/web/package.json', import.meta.url));
const ts = require('typescript');
const element = (type, props) => ({ type, props });
const dependencies = {
  'react/jsx-runtime': { jsx: element, jsxs: element },
  'lucide-react': {},
  '../../components/preferences-provider': { usePreferences: () => ({ resolvedLocale: 'zh-CN' }) },
  '../../lib/use-account-quotas': { useAccountQuotas: () => () => 480 },
  '../../lib/offline-access': {},
  '../../components/use-clipboard-copy': {},
  './maintenance-hint': { MaintenanceHint: 'MaintenanceHint' },
  './recoverable-export-control': { RecoverableExportControl: 'Control' },
  './export-presets-panel': { ExportPresetsPanel: 'Presets' },
  '../../lib/api': { getConversationExportUrl: () => '/synthetic-export' },
  '../../lib/export-usage': {},
  '@tanstack/react-query': {
    useQuery: () => ({ data: [], isSuccess: true }), useQueryClient: () => ({}),
  },
};
function load(file, initial) {
  let ordinal = 0;
  const react = { useEffect() {}, useRef: value => ({ current: value }),
    useState: value => [initial && ordinal++ === 0 ? initial : value, () => {}] };
  const mod = { exports: {} };
  const source = readFileSync(new URL('../../apps/web/features/exporting/' + file, import.meta.url), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  new Function('require', 'module', 'exports', code)(name => {
    if (name === 'react') return react;
    assert.ok(name in dependencies, name); return dependencies[name];
  }, mod, mod.exports);
  return mod.exports;
}
function walk(node) {
  if (!node || typeof node !== 'object') return [];
  if (Array.isArray(node)) return node.flatMap(walk);
  return [node, ...walk(node.props?.children)];
}
for (const format of ['markdown', 'canjson']) {
  test(`${format} posts the complete selection, retains fallback options and disables an empty selection`, () => {
    const { ExportPanel } = load('export-panel.tsx');
    const selection = Array.from({ length: 15000 }, (_, i) => `cab00000-0000-4000-8000-${String(i).padStart(12, '0')}`);
    const control = (selectedMessageIds, selectedScope) => walk(ExportPanel({
      conversationId: 'synthetic', selectedMessageIds, stateRef: { current: {
        format, selectedScope, includeDescription: true, includeAnnotations: true, includeSourceRefs: false,
      } },
    })).find(node => node.type === 'Control').props;
    const scoped = control(selection, true);
    assert.equal(scoped.disabled, false);
    assert.equal(scoped.plainDownload.href, '/api/conversations/synthetic/exports');
    assert.equal(scoped.plainDownload.requestBody, scoped.request);
    assert.deepEqual(scoped.request.message_ids, selection);
    assert.equal(scoped.request.include_description, true);
    assert.equal(scoped.request.annotation_scope, 'all');
    assert.equal(scoped.request.include_source_refs, false);
    assert.equal(control([], true).disabled, true);
    const whole = control(selection, false);
    assert.deepEqual(whole.plainDownload, { href: '/synthetic-export' });
    assert.equal(whole.request.message_ids, undefined);
  });
}
for (const [split, attachments, expected] of [[false, true, []], [true, false, []], [true, true, ['explicit-file']]]) {
  test(`real export panel honors split=${split}, attachments=${attachments} without silent omission`, () => {
    const { ExportPanel } = load('export-panel.tsx');
    const view = ExportPanel({ conversationId: 'synthetic', selectedMessageIds: [], stateRef: {
      current: { split, includeAttachments: attachments, excludedAttachmentIds: ['explicit-file'] },
    } });
    const control = walk(view).find(node => node.type === 'Control');
    assert.equal(control.props.request.context_split, split);
    assert.deepEqual(control.props.request.context_excluded_attachment_ids, expected);
    assert.equal(control.props.renderDelivery('download').props.multipart, split);
  });
}
for (const status of ['available', 'expired']) {
  test(`multipart ${status} delivery offers independent downloads or one group regeneration`, () => {
    const parts = [1, 2].map(n => ({ artifact_id: `part-${n}`, part_index: n, filename: `part-${n}.zip`, byte_size: 200 }));
    const { ExportArtifactDelivery } = load('export-artifact-delivery.tsx', { status: { status, parts }, error: false });
    const shell = ExportArtifactDelivery({ artifactId: 'part-1', scope: 'synthetic' });
    const view = shell.type(shell.props);
    const nodes = walk(view);
    if (status === 'available') {
      const children = nodes.filter(node => node.type === ExportArtifactDelivery);
      assert.deepEqual(children.map(node => node.props.artifactId), ['part-1', 'part-2']);
      assert.ok(children.every(node => node.props.single));
    } else {
      assert.equal(nodes.filter(node => node.type === ExportArtifactDelivery).length, 0);
      assert.equal(nodes.filter(node => node.props?.['data-testid'] === 'task-result-download').length, 1);
      assert.ok(JSON.stringify(view).includes('重新生成'));
    }
  });
}
