"use strict";
window.BookingStorage = (() => {
  const key = 'reservation-ledger.bookings.v1';
  function snapshot() {
    let raw;
    try { raw = window.localStorage.getItem(key); }
    catch { throw new Error('予約データにアクセスできません。ブラウザの保存設定を確認してください。'); }
    if (raw === null) return { raw, reservations: [] };
    try { return { raw, reservations: Reservations.validateData(JSON.parse(raw)) }; }
    catch { throw new Error('保存された予約データが不正です。既存データを保護するため登録・キャンセルを停止しています。保存データを確認してください。'); }
  }
  function write(reservations, { beforeSetItem } = {}) {
    const data = { version: 1, reservations };
    Reservations.validateData(data);
    const serialized = JSON.stringify(data);
    // 登録・変更の期限は全件検証・JSON化の後に確認。ガードの案内を保存エラーで隠さない。
    if (beforeSetItem !== undefined) beforeSetItem();
    try { window.localStorage.setItem(key, serialized); }
    catch { throw new Error('予約データを保存できませんでした。保存容量やブラウザの設定を確認してください。操作は完了していません。'); }
  }
  function read() { return snapshot().reservations; }
  return { key, read, write, snapshot };
})();
