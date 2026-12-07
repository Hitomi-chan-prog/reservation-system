"use strict";
// 検索計算のみ。保存データの全件検証と取得、画面、ICS状態管理は呼び出し側の責務。
window.AvailabilitySearch = (() => {
  const dayMs = 86400000;
  const fail = message => { throw new Error(message); };
  const isTime = value => Number.isSafeInteger(value) && Number.isFinite(new Date(value).getTime());
  function checkNow(now) {
    if (!isTime(now)) fail('現在時刻を確認できません。');
  }
  function dateKey(day) {
    const date = new Date(day);
    if (date.getUTCFullYear() < 1 || date.getUTCFullYear() > 9999) fail('対応できない日付です。');
    return date.toISOString().slice(0, 10);
  }
  function parseDate(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) fail('正しい日付を指定してください。');
    const [year, month, day] = value.split('-').map(Number);
    const date = new Date(0);
    date.setUTCFullYear(year, month - 1, day);
    if (year < 1 || date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) {
      fail('正しい日付を指定してください。');
    }
    return date.getTime();
  }
  function defaultPeriod(now = Date.now()) {
    checkNow(now);
    const today = Calendar.today(now).getTime();
    return { startDate: dateKey(today + dayMs), endDate: dateKey(today + 14 * dayMs) };
  }
  function validateCriteria(criteria, now = Date.now()) {
    checkNow(now);
    if (!criteria || !criteria.startDate || !criteria.endDate) fail('検索開始日と終了日を入力してください。');
    const startDay = parseDate(criteria.startDate);
    const endDay = parseDate(criteria.endDate);
    if (startDay > endDay) fail('検索開始日は終了日以前を指定してください。');
    const dayCount = (endDay - startDay) / dayMs + 1;
    if (dayCount > 14) fail('検索期間は14暦日以内で指定してください。');
    if (startDay < Calendar.today(now).getTime()) fail('今日以降の日付を指定してください。');
    return { startDate: criteria.startDate, endDate: criteria.endDate, startDay, endDay, dayCount };
  }
  function checkRanges(items, statuses) {
    if (!Array.isArray(items) || items.some(item => !item || !isTime(item.start) || !isTime(item.end) ||
        item.start >= item.end || !statuses.includes(item.status))) fail('空き状況の判定に必要なデータが不正です。');
  }
  function calculate({ criteria, now = Date.now(), icsStatus, events, reservations }) {
    const period = validateCriteria(criteria, now);
    // 取得失敗を空配列で代替しないため、予約配列は省略不可。
    checkRanges(reservations, ['confirmed', 'cancelled']);
    if (!['ready', 'unloaded', 'loading', 'error'].includes(icsStatus)) fail('ICS状態が不正です。');
    if (icsStatus === 'ready') checkRanges(events, ['CONFIRMED', 'TENTATIVE', 'CANCELLED']);
    const checked = icsStatus === 'ready' || icsStatus === 'unloaded';
    const confirmed = reservations.filter(item => item.status === 'confirmed');
    const activeEvents = icsStatus === 'ready' ? events : [];
    const days = [];
    let total = 0;
    for (let day = period.startDay; day <= period.endDay; day += dayMs) {
      const date = new Date(day);
      const isBusinessDay = date.getUTCDay() >= 1 && date.getUTCDay() <= 5;
      const slots = [];
      if (checked && isBusinessDay) {
        const workingRange = { start: Calendar.slotRange(date, 0).start, end: Calendar.slotRange(date, 17).end };
        const booked = confirmed.filter(item => Calendar.overlaps(item, workingRange));
        const planned = activeEvents.filter(item => Calendar.overlaps(item, workingRange));
        for (let slot = 0; slot < 18; slot += 1) {
          const range = Calendar.slotRange(date, slot);
          if (Reservations.canAcceptStart(range.start, now) &&
              Calendar.availability(date, slot, planned, booked).state === 'available') slots.push(range);
        }
      }
      const count = checked ? slots.length : null;
      days.push({ date: dateKey(day), isBusinessDay, slots, count });
      total += slots.length;
    }
    // ICS確認不能は「0件」と区別する。日付を維持し、候補を返さない。
    return { criteria: period, icsStatus, days, total: checked ? total : null };
  }
  return { defaultPeriod, validateCriteria, calculate };
})();
