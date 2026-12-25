#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const htmlPath = path.join(__dirname, '..', 'index.html');
const html = fs.readFileSync(htmlPath, 'utf8');
const scriptMatch = html.match(/<script>\s*([\s\S]*?)<\/script>/);
if (!scriptMatch) {
  console.error('inline script not found');
  process.exit(1);
}

function extractFn(src, name) {
  const start = src.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('missing function ' + name);
  let i = src.indexOf('{', start);
  let depth = 0;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('unclosed function ' + name);
}

const src = scriptMatch[1];
const helpers = [
  'var WD = [\'일\', \'월\', \'화\', \'수\', \'목\', \'금\', \'토\'];',
  extractFn(src, 'esc'),
  extractFn(src, 'isoToDate'),
  extractFn(src, 'weekdayKo'),
  extractFn(src, 'safeUrl'),
  extractFn(src, 'safeHref'),
  extractFn(src, 'safeSrc'),
  extractFn(src, 'mdLink'),
  extractFn(src, 'fmtKst'),
  extractFn(src, 'staleBadgeText'),
].join('\n');

const context = { console };
vm.createContext(context);
vm.runInContext(helpers, context);

let failed = 0;
function assert(cond, msg) {
  if (!cond) {
    failed++;
    console.error('FAIL:', msg);
  } else {
    console.log('ok:', msg);
  }
}

assert(context.weekdayKo('2026-12-27') === '일', '2026-12-27 is Sunday in KST/UTC noon');
assert(context.weekdayKo('2026-12-28') === '월', '2026-12-28 is Monday');
assert(context.weekdayKo('2027-01-10') === '일', '2027-01-10 is Sunday');

const mdJs = context.mdLink('[click](javascript:alert(1))');
assert(!/javascript:/i.test(mdJs), 'mdLink neutralizes javascript: URL');
assert(!/<a\s/i.test(mdJs), 'mdLink does not emit an anchor for javascript: URL');
assert(mdJs.indexOf('click') !== -1, 'mdLink keeps the visible label');

const mdOk = context.mdLink('[Apple](https://developer.apple.com/weatherkit/data-source-attribution/)');
assert(mdOk.indexOf('href="https://developer.apple.com/weatherkit/data-source-attribution/"') !== -1, 'mdLink keeps https URLs');

assert(context.safeHref('javascript:alert(1)') === '', 'safeHref rejects javascript:');
assert(context.safeHref('JAVASCRIPT:alert(1)') === '', 'safeHref rejects mixed-case javascript:');
assert(context.safeHref('data:text/html,hi') === '', 'safeHref rejects data:');
assert(context.safeHref('https://nol.yanolja.com/stay/domestic/3016118').indexOf('https://') === 0, 'safeHref allows https lodging URL');
assert(context.safeHref('http://www.high1.com/webcam/pop_webcam.do?ch=1').indexOf('http://') === 0, 'safeHref allows http CCTV URL');
assert(context.safeSrc('assets/banner-welli.jpg') === 'assets/banner-welli.jpg', 'safeSrc allows relative banner path');
assert(context.safeSrc('javascript:alert(1)') === '', 'safeSrc rejects javascript: banner');
assert(context.safeSrc('https://guyster323.github.io/ski-weather/assets/banner-welli.jpg').indexOf('https://') === 0, 'safeSrc allows https banner');

const staleTab = { stale: true, stale_from_kst: '2026-12-22T09:03:09+09:00' };
const freshTab = { stale: false, updated_at_kst: '2026-12-26T06:50:24+09:00' };
assert(context.staleBadgeText(staleTab).indexOf('이전 값') === 0, 'stale tab badge renders 이전 값');
assert(context.staleBadgeText(staleTab).indexOf('2026.12.22 09:03') !== -1, 'stale tab badge includes original timestamp');
assert(context.staleBadgeText(freshTab) === '', 'fresh tab badge is absent');
assert(context.staleBadgeText({}) === '', 'tab without stale flag has no 이전 값 badge');
assert(html.indexOf('이전 값') !== -1, 'index.html contains 이전 값 label');
assert(html.indexOf('t.stale === true') !== -1, 'tab renderer checks stale === true');

if (failed) {
  console.error(failed + ' frontend assertion(s) failed');
  process.exit(1);
}
console.log('frontend tests passed');
