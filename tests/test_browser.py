"""実行: python tests/test_browser.py（検証環境のみPython Playwrightが必要）"""
from pathlib import Path
from playwright.sync_api import sync_playwright
import json
import os
import re
import csv
import io
import hashlib
from icalendar import Calendar as ExternalCalendar
from datetime import datetime, timezone, timedelta
ROOT = Path(__file__).resolve().parents[1]
SAMPLE = next((ROOT / 'samples').glob('*.ics'))
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'])
    context = browser.new_context(timezone_id='America/Los_Angeles')
    page = context.new_page()
    errors = []
    passed = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    # カレンダーでも受付期限を適用するため、初期ICS/UI検証もサンプルの週で時計を固定。
    page.clock.install(time=datetime(2026,6,28,tzinfo=timezone.utc))
    page.clock.pause_at(datetime(2026,6,29,tzinfo=timezone.utc))
    page.goto(os.environ.get('TEST_URL', (ROOT / 'index.html').as_uri()))
    assert page.locator('#calendar-body td').count() == 90
    assert page.locator('td.reserved').count() == 0
    assert page.locator('td.busy').count() == 0
    page.locator('#ics-file').set_input_files(str(SAMPLE))
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('importedEvents.size === 300')
    events = page.evaluate('[...importedEvents.values()]')
    assert events[0]['start'] == 1782865800000 # 2026-07-01 09:30 JST
    assert events[0]['end'] == 1782869400000
    # サンプル全300件の開始・終了をPython側の独立した日時変換で照合
    source = SAMPLE.read_text()
    for field, key in [('DTSTART', 'start'), ('DTEND', 'end')]:
        values = re.findall(field + r';TZID=Asia/Tokyo:(\d{8}T\d{6})', source)
        assert len(values) == 300
        for item, value in zip(events, values):
            expected = datetime.strptime(value, '%Y%m%dT%H%M%S').replace(tzinfo=timezone(timedelta(hours=9)))
            assert item[key] == int(expected.timestamp() * 1000)

    page.evaluate('displayedMonday = new Date(Date.UTC(2026,5,29)); renderCalendar()')
    assert page.locator('td.busy').count() > 0
    assert page.locator('td button').count() > 0
    # 7/1 09:00空き、09:30・10:00予定あり、10:30空き
    assert page.locator('#calendar-body tr').nth(0).locator('td').nth(2).locator('button').count() == 1
    assert page.locator('#calendar-body tr').nth(1).locator('td').nth(2).get_attribute('class') == 'busy'
    assert page.locator('#calendar-body tr').nth(2).locator('td').nth(2).get_attribute('class') == 'busy'
    assert page.locator('#calendar-body tr').nth(3).locator('td').nth(2).locator('button').count() == 1
    page.locator('td.busy').first.click()
    assert not page.locator('#reservation-dialog').evaluate('(e) => e.open')
    page.locator('td button:enabled').first.click()
    assert page.locator('#reservation-dialog').evaluate('(e) => e.open')
    page.locator('.close-button').click()
    page.locator('#ics-file').set_input_files(str(SAMPLE))
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('importedEvents.size === 300')
    assert page.evaluate('importedEvents.size') == 300
    def event(uid, start='20260701T101500', end='20260701T111500', extra='', summary='検証'):
        return f'BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:{uid}\nDTSTART:{start}\nDTEND:{end}\nSUMMARY:{summary}\n{extra}END:VEVENT\nEND:VCALENDAR\n'
    def file(name, source):
        return {'name': name, 'mimeType': 'text/calendar', 'buffer': source.encode()}
    page.locator('#ics-file').set_input_files([file('a.ics', event('a')), file('b.ics', event('b'))])
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('importedEvents.size === 302')
    page.locator('#ics-file').set_input_files(file('bad.ics', event('bad', extra='RRULE:FREQ=DAILY\n')))
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('document.getElementById("import-error").textContent.includes("RRULE")')
    assert page.evaluate('importedEvents.size') == 302
    page.locator('#ics-file').set_input_files(file('invalid.ics', 'invalid'))
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('document.getElementById("import-error").textContent.includes("VCALENDAR")')
    assert page.evaluate('importedEvents.size') == 302
    # ドラッグ＆ドロップ
    page.evaluate('''source => { const dt = new DataTransfer(); dt.items.add(new File([source], 'drop.ics', {type:'text/calendar'})); document.getElementById('drop-zone').dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles:true})); }''', event('drop'))
    page.wait_for_function('importedEvents.size === 303')
    page.evaluate('async () => { await importQueue; }')
    label = page.locator('#week-label').inner_text()
    page.locator('#next-week').click()
    assert page.locator('#week-label').inner_text() != label
    page.locator('#previous-week').click()
    assert page.locator('#week-label').inner_text() == label
    page.evaluate('displayedMonday = new Date(Date.UTC(2026,9,5)); renderCalendar()')
    assert page.locator('td.busy').count() > 0
    page.locator('#current-week').click()
    assert page.evaluate('displayedMonday.getTime() === Calendar.startOfWeek(Calendar.today()).getTime()')
    # 純粋な判定関数とパーサーの境界テスト（ブラウザTZは米国）
    results = page.evaluate(r'''() => {
      const wrap = body => `BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:test\n${body}\nEND:VEVENT\nEND:VCALENDAR`;
      const parse = body => ICSParser.parse(wrap(body))[0];
      const base = parse('DTSTART:20260701T101500\nDTEND:20260701T111500\nSUMMARY:安全\\,表示\\n折り返し\n 続き');
      const date = new Date(Date.UTC(2026,6,1));
      const states = [2,3,4,5].map(slot => Calendar.availability(date,slot,[base],[]).state);
      if (JSON.stringify(states) !== JSON.stringify(['busy','busy','busy','available'])) throw Error('partial overlap');
      const utc = parse('DTSTART:20260701T011500Z\nDTEND:20260701T021500Z');
      if (utc.start !== base.start || utc.end !== base.end) throw Error('UTC');
      if (base.summary !== '安全,表示\n折り返し続き') throw Error('text');
      const all = parse('DTSTART;VALUE=DATE:20260701\nDTEND;VALUE=DATE:20260702');
      if ([0,17].some(s => Calendar.availability(date,s,[all],[]).state !== 'busy')) throw Error('all day');
      if (Calendar.availability(new Date(Date.UTC(2026,6,2)),0,[all],[]).state !== 'available') throw Error('exclusive end');
      const overnight = parse('DTSTART:20260630T233000\nDTEND:20260701T093000');
      if (Calendar.availability(date,0,[overnight],[]).state !== 'busy' || Calendar.availability(date,1,[overnight],[]).state !== 'available') throw Error('overnight');
      const cancelled = {...all,status:'CANCELLED'};
      if (Calendar.availability(date,0,[cancelled],[]).state !== 'available') throw Error('cancelled');
      if (Calendar.availability(date,3,[base,utc],[]).busy.length !== 2) throw Error('overlapping events');
      for (const body of ['DTSTART;TZID=Europe/London:20260701T100000\nDTEND:20260701T110000','DTSTART:20260230T100000\nDTEND:20260301T110000','DTSTART:20260701T110000\nDTEND:20260701T100000']) {
        let failed = false; try { parse(body); } catch { failed = true; } if (!failed) throw Error('invalid accepted');
      }
      return states;
    }''')
    page.locator('#clear-files').click()
    assert page.evaluate('importedEvents.size') == 0
    assert page.locator('td.busy').count() == 0
    assert '未読み込み' in page.locator('#import-status').inner_text()
    passed.append('既存機能・300件・日時照合・重複判定・画面操作')

    def parse_ics(source):
        return page.evaluate('(source) => ICSParser.parse(source)', source)

    def reject_ics(source, expected):
        result = page.evaluate('''source => {
            try { ICSParser.parse(source); return {accepted: true}; }
            catch (error) { return {accepted: false, message: error.message}; }
        }''', source)
        assert not result['accepted'], source
        assert expected in result['message'], result

    def load(name, source):
        page.locator('#ics-file').set_input_files(file(name, source))
        page.evaluate('async () => { await importQueue; }')

    for encoded, decoded in [
        (r'C:\\work', 'C:\\work'),
        (r'backslash\\', 'backslash\\'),
        (r'literal\\n', 'literal\\n'),
        (r'a\nb\Nc\,d\;e', 'a\nb\nc,d;e'),
        ('普通の予定', '普通の予定'),
    ]:
        assert parse_ics(event('escape', summary=encoded))[0]['summary'] == decoded
    passed.append('正常エスケープ')
    for summary in [r'invalid\q', 'incomplete' + '\\']:
        reject_ics(event('invalid-escape', summary=summary), 'エスケープ')
    passed.append('不正エスケープ拒否')

    assert len(parse_ics(event('scale'))) == 1
    assert len(parse_ics(event('scale').replace('VERSION:2.0', 'VERSION:2.0\nCALSCALE:GREGORIAN'))) == 1
    for scale in ['JULIAN', '']:
        reject_ics(event('scale').replace('VERSION:2.0', 'VERSION:2.0\nCALSCALE:' + scale), '暦')
    passed.append('CALSCALE許可・拒否')

    for field in ['DTSTART', 'DTEND']:
        for param in ['TZID', 'VALUE']:
            reject_ics(event('empty-param').replace(field + ':', field + ';' + param + '="":'),
                       'タイムゾーン' if param == 'TZID' else '日時形式')
    floating = parse_ics(event('normal'))[0]
    tokyo = parse_ics(event('normal').replace('DTSTART:', 'DTSTART;TZID=Asia/Tokyo:').replace('DTEND:', 'DTEND;TZID=Asia/Tokyo:'))[0]
    explicit_type = parse_ics(event('normal').replace('DTSTART:', 'DTSTART;VALUE=DATE-TIME:').replace('DTEND:', 'DTEND;VALUE=DATE-TIME:'))[0]
    assert floating['start'] == tokyo['start'] == explicit_type['start']
    passed.append('空パラメーター拒否・正常日時維持')

    # 片側の引用符を拒否し、正常な引用・非引用形式は同じ日時に変換する。
    for field in ['DTSTART', 'DTEND']:
        for parameter in ['TZID=Asia/Tokyo"', 'TZID="Asia/Tokyo', 'VALUE=DATE-TIME"']:
            source = event('quote').replace(field + ':', field + ';' + parameter + ':')
            reject_ics(source, 'ICS構文')
        for parameter in ['TZID="Asia/Tokyo"', 'TZID=Asia/Tokyo', 'VALUE="DATE-TIME"']:
            parsed = parse_ics(event('quote').replace(field + ':', field + ';' + parameter + ':'))[0]
            assert parsed['start'] == floating['start']
            assert parsed['end'] == floating['end']
    passed.append('パラメーター引用符の許可・拒否')

    page.locator('#clear-files').click()
    load('update.ics', event('same', start='20260701T100000', end='20260701T103000'))
    original_start = page.evaluate('importedEvents.get("same").start')
    load('update.ics', event('same', start='20260701T140000', end='20260701T143000'))
    assert page.evaluate('importedEvents.size') == 1
    assert page.evaluate('importedEvents.get("same").start') == original_start + 4 * 3600000
    page.evaluate('displayedMonday = new Date(Date.UTC(2026,5,29)); renderCalendar()')
    assert page.locator('td.busy').count() == 1
    passed.append('同一UID日時更新')
    load('status.ics', event('same', start='20260701T140000', end='20260701T143000', extra='STATUS:CANCELLED\n'))
    assert page.evaluate('importedEvents.size') == 1
    assert page.evaluate('importedEvents.get("same").status') == 'CANCELLED'
    assert page.locator('td.busy').count() == 0
    load('status.ics', event('same', extra='STATUS:CONFIRMED\n'))
    assert page.evaluate('importedEvents.get("same").status') == 'CONFIRMED'
    assert page.locator('td.busy').count() == 3
    passed.append('同一UID状態更新')

    before = page.evaluate('JSON.stringify([...importedEvents])')
    files_before = page.evaluate('JSON.stringify([...importedFiles])')
    good = event('should-not-import')
    bad = event('bad-tail', extra='RRULE:FREQ=DAILY\n')
    combined = good.replace('END:VCALENDAR\n', '') + bad.split('VERSION:2.0\n', 1)[1]
    load('atomic.ics', combined)
    assert 'RRULE' in page.locator('#import-error').inner_text()
    assert page.evaluate('JSON.stringify([...importedEvents])') == before
    assert page.evaluate('JSON.stringify([...importedFiles])') == files_before
    passed.append('後続VEVENT不正時の全体取り消し')

    # 実際の時間を待たず、FileReaderの完了を手動制御して競合を再現。
    page.evaluate('''() => {
        window.NativeReader = window.FileReader;
        window.FileReader = class {
            readAsText(file) {
                window.pendingRead = {reader: this, file};
            }
        };
    }''')
    page.locator('#ics-file').set_input_files(file('pending.ics', event('stale')))
    page.wait_for_function('Boolean(window.pendingRead)')
    page.locator('#clear-files').click()
    assert page.evaluate('importedEvents.size === 0 && importedFiles.size === 0')
    page.evaluate('() => { window.FileReader = window.NativeReader; }')
    page.locator('#ics-file').set_input_files(file('fresh.ics', event('fresh')))
    page.evaluate('''async stale => {
        pendingRead.reader.result = stale;
        pendingRead.reader.onload();
        await importQueue;
    }''', event('stale'))
    assert page.evaluate('[...importedEvents.keys()]') == ['fresh']
    assert page.evaluate('[...importedFiles.keys()]') == ['fresh.ics']
    assert not page.locator('#import-error').inner_text()
    passed.append('読み込み途中クリア・再取り込み')

    page.locator('#clear-files').click()
    payload = '<img src=x onerror="window.icsXSS=true"><script>window.icsXSS=true</script>'
    load('xss.ics', event('xss', summary=payload))
    busy = page.locator('td.busy').first
    assert busy.get_attribute('title') == payload
    assert payload in busy.get_attribute('aria-label')
    assert page.locator('#calendar-body img, #calendar-body script').count() == 0
    assert page.evaluate('window.icsXSS === undefined')
    busy.click()
    assert not page.locator('#reservation-dialog').evaluate('(element) => element.open')
    passed.append('ICS由来HTMLの安全な表示')
    page.locator('#clear-files').click()

    # 読込失敗を再現し正常データ保持
    page.locator('#ics-file').set_input_files(str(SAMPLE))
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('importedEvents.size === 300')
    page.evaluate('''() => { window.FileReader = class { readAsText() { this.onerror(); } }; }''')
    page.locator('#ics-file').set_input_files(file('read-fail.ics', event('fail')))
    page.evaluate('async () => { await importQueue; }')
    page.wait_for_function('document.getElementById("import-error").textContent.includes("読み込めません")')
    assert page.evaluate('importedEvents.size') == 300
    assert not errors, errors
    # STEP 3: 各テストで新しいブラウザコンテキストを使い保存領域を分離する。
    failures = []
    url = os.environ.get('TEST_URL', (ROOT / 'index.html').as_uri())
    empty_ics = 'BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n'

    def freeze(target):
        baseline = datetime(2026, 6, 29, tzinfo=timezone.utc)
        # install後のわずかな経過時間を吸収し、未来の基準時刻へ進めて停止する。
        target.clock.install(time=baseline - timedelta(days=1))
        target.clock.pause_at(baseline)

    def read_bookings(target):
        return target.evaluate('BookingStorage.read()')

    def load_ics(target, source=empty_ics, name='empty.ics'):
        target.locator('#ics-file').set_input_files(file(name, source))
        target.evaluate('async () => { await importQueue; }')

    def slot(target, index=2):
        return target.locator('#calendar-body tr').nth(index).locator('td').nth(0)

    def open_booking(target, index=2):
        slot(target, index).locator('button').click()
        target.locator('#customer-name').fill('  山田 花子  ')
        target.locator('#customer-email').fill('  hanako@example.com  ')

    def book(target, index=2):
        load_ics(target)
        open_booking(target, index)
        target.locator('#confirm-booking').click()
        assert not target.locator('#reservation-dialog').evaluate('(e) => e.open'), target.locator('#booking-error').inner_text()

    def run_booking_test(label, callback, timezone_id='America/Los_Angeles'):
        isolated = browser.new_context(timezone_id=timezone_id)
        target = isolated.new_page()
        page_errors = []
        isolated.on('page', lambda other: other.on('pageerror', lambda error: page_errors.append(str(error))))
        target.on('pageerror', lambda error: page_errors.append(str(error)))
        try:
            freeze(target)
            target.goto(url)
            callback(target, isolated)
            assert not page_errors, page_errors
            passed.append(label)
        except Exception as error:
            import traceback
            failures.append({'test': label, 'error': traceback.format_exc()})
        finally:
            errors.extend(page_errors)
            isolated.close()

    def registration(target, _):
        assert '予約はまだありません' in target.locator('#reservation-list').inner_text()
        book(target)
        saved = read_bookings(target)
        assert len(saved) == 1
        item = saved[0]
        assert item['name'] == '山田 花子' and item['email'] == 'hanako@example.com'
        assert item['end'] - item['start'] == 1800000
        assert item['status'] == 'confirmed' and item['cancelledAt'] is None
        assert item['id'] and item['createdAt'] == int(datetime(2026, 6, 29, tzinfo=timezone.utc).timestamp() * 1000)
        assert '予約を登録しました' in target.locator('#operation-status').inner_text()
        assert slot(target).get_attribute('class') == 'reserved'
        assert slot(target).locator('button').count() == 0
    run_booking_test('STEP3 予約登録・入力正規化・一覧即時反映', registration)

    def invalid_inputs(target, _):
        load_ics(target)
        open_booking(target)
        for name, email in [('', ''), ('   ', 'a@example.com'), ('a', ''), ('a', 'bad'), ('a' * 101, 'a@example.com'), ('a', 'a' * 243 + '@example.com')]:
            target.locator('#customer-name').fill(name)
            target.locator('#customer-email').fill(email)
            target.locator('#confirm-booking').click()
            assert target.locator('#booking-error').inner_text()
            assert not read_bookings(target)
        # 上限ちょうどは受理する。
        target.locator('#customer-name').fill('あ' * 100)
        target.locator('#customer-email').fill('a' * 242 + '@example.com')
        target.locator('#confirm-booking').click()
        assert len(read_bookings(target)) == 1
    run_booking_test('STEP3 必須・メール形式・100文字と254文字境界', invalid_inputs)

    def duplicate(target, _):
        book(target)
        target.evaluate('openReservationDialog(dateAt(0),2)')
        result = target.evaluate('''() => {
            try { Reservations.register({...reservations[0],name:'他の人',email:'b@example.com',...bookingContext('booking')}); return ''; }
            catch (error) { return error.message; }
        }''')
        assert '予約' in result and len(read_bookings(target)) == 1
    run_booking_test('STEP3 同一枠への再予約拒否', duplicate)

    def busy_slot(target, _):
        load_ics(target, event('busy', start='20260629T100000', end='20260629T103000'))
        assert slot(target).get_attribute('class') == 'busy'
        assert slot(target).locator('button').count() == 0
        slot(target).click()
        assert not target.locator('#reservation-dialog').evaluate('(e) => e.open')
        target.evaluate('openReservationDialog(dateAt(0),2)')
        target.locator('#customer-name').fill('a')
        target.locator('#customer-email').fill('a@example.com')
        target.locator('#confirm-booking').click()
        assert 'ICS予定' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
    run_booking_test('STEP3 ICS予定枠の表示・登録拒否', busy_slot)

    # STEP 6: 未読み込み自体は禁止せず、未確認チェックなしの送信を拒否する。
    def unloaded(target, _):
        open_booking(target)
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form) => form.requestSubmit()')
        assert 'ICS' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
    run_booking_test('STEP3/6 ICS未読み込み・確認チェックなしの確定拒否', unloaded)

    def past(target, _):
        load_ics(target)
        assert slot(target,0).locator('button').is_disabled()
        # UIの選択不可を確認した後、入力画面を直接開き保存関数の保護も検証する。
        target.evaluate('openReservationDialog(dateAt(0),0)')
        target.locator('#customer-name').fill('過去の入力')
        target.locator('#customer-email').fill('past@example.com')
        # STEP9: UIでも期限超過を無効化。直接送信して保存側の拒否も継続検証する。
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form)=>form.requestSubmit()')
        assert '開始済み' in target.locator('#booking-error').inner_text()
        target.locator('#dismiss-booking').click()
        target.locator('#previous-week').click()
        assert slot(target).locator('button').is_disabled()
        target.evaluate('openReservationDialog(dateAt(0),2)')
        target.locator('#customer-name').fill('過去の入力')
        target.locator('#customer-email').fill('past@example.com')
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form)=>form.requestSubmit()')
        assert not read_bookings(target)
    run_booking_test('STEP3 過去・開始時刻一致の予約拒否', past)

    def recheck_ics(target, _):
        load_ics(target)
        open_booking(target)
        # ダイアログ表示後にICS更新。実際の読み込み処理を通す。
        target.evaluate('''source => showSelectedFiles([new File([source],'late.ics')])''', event('late', start='20260629T101500', end='20260629T104500'))
        target.evaluate('async () => { await importQueue; }')
        target.locator('#confirm-booking').click()
        assert 'ICS予定' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
    run_booking_test('STEP3 確定直前ICS再判定', recheck_ics)

    def recheck_storage(target, _):
        load_ics(target)
        open_booking(target)
        # storageイベントを待つ前でも、確定時の再読込で他予約を検出する。
        target.evaluate('''() => {
            const range=Calendar.slotRange(dateAt(0),2);
            BookingStorage.write([{id:'external',name:'別予約',email:'other@example.com',...range,status:'confirmed',createdAt:Date.now(),cancelledAt:null}]);
        }''')
        target.locator('#confirm-booking').click()
        assert '予約' in target.locator('#booking-error').inner_text()
        assert len(read_bookings(target)) == 1
        assert slot(target).get_attribute('class') == 'reserved'
    run_booking_test('STEP3 確定直前localStorage再判定', recheck_storage)

    # STEP 6: 再読み込み後も予約は保持し、外部未確認への同意だけを再取得する。
    def persistence(target, _):
        book(target)
        raw = target.evaluate('JSON.parse(localStorage.getItem(BookingStorage.key))')
        assert raw['version'] == 1 and len(raw['reservations']) == 1
        assert set(raw) == {'version', 'reservations'}
        target.reload()
        assert len(read_bookings(target)) == 1
        assert slot(target).get_attribute('class') == 'reserved'
        assert target.evaluate('importedEvents.size === 0 && importedFiles.size === 0')
        open_booking(target, 3)
        assert target.locator('#confirm-booking').is_disabled()
    run_booking_test('STEP3/6 保存・再読み込み復元・未確認同意リセット', persistence)

    def cancel_booking(target, _):
        book(target)
        target.locator('#reservation-list .cancel-reservation-button').click()
        assert target.locator('#cancel-dialog').evaluate('(e) => e.open')
        assert '山田 花子' in target.locator('#cancel-detail').inner_text()
        target.locator('#dismiss-cancel').click()
        assert read_bookings(target)[0]['status'] == 'confirmed'
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.locator('#confirm-cancel').click()
        saved = read_bookings(target)[0]
        assert saved['status'] == 'cancelled' and saved['cancelledAt'] is not None
        assert slot(target).locator('button').count() == 1
        assert target.locator('#reservation-list .cancel-reservation-button').count() == 0
        target.locator('#cancelled-tab').click()
        assert target.locator('#reservation-list .cancel-reservation-button').count() == 0
        result = target.evaluate('''() => { try { Reservations.cancel(reservations[0].id); return ''; } catch(e) { return e.message; } }''')
        assert 'キャンセル済み' in result
        target.reload()
        assert read_bookings(target)[0]['status'] == 'cancelled'
        target.locator('#cancelled-tab').click()
        assert 'キャンセル済み' in target.locator('#reservation-list').inner_text()
    run_booking_test('STEP3 キャンセル確認・解除・再取消拒否・再読込保持', cancel_booking)

    def conflict(target, _):
        book(target)
        load_ics(target, event('conflict', start='20260629T100000', end='20260629T103000'))
        assert '競合' in target.locator('#conflict-warning').inner_text()
        assert read_bookings(target)[0]['status'] == 'confirmed'
        assert slot(target).get_attribute('class') == 'reserved'
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.locator('#confirm-cancel').click()
        assert slot(target).get_attribute('class') == 'busy'
    run_booking_test('STEP3 ICS競合警告・予約保護・取消後ICS枠維持', conflict)

    def corrupt_storage(target, _):
        for raw in ['not-json', '{"version":2,"reservations":[]}', '{"version":1,"reservations":[{}]}']:
            target.evaluate('raw => localStorage.setItem(BookingStorage.key,raw)', raw)
            target.reload()
            assert '不正' in target.locator('#storage-error').inner_text()
            load_ics(target)
            open_booking(target)
            target.locator('#confirm-booking').click()
            assert '不正' in target.locator('#booking-error').inner_text()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
            assert not target.locator('#operation-status').inner_text()
            target.locator('#dismiss-booking').click()
    run_booking_test('STEP3 不正保存データ・未知バージョンを保護', corrupt_storage)

    def save_failure(target, _):
        load_ics(target)
        open_booking(target)
        target.evaluate('''() => { Storage.prototype.setItem = function() { throw new DOMException('full','QuotaExceededError'); }; }''')
        target.locator('#confirm-booking').click()
        assert '保存できません' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
        assert not target.locator('#operation-status').inner_text()
        assert slot(target).get_attribute('class') != 'reserved'
    run_booking_test('STEP3 容量不足時に成功扱いしない', save_failure)

    def denied_storage(target, _):
        target.evaluate('''() => { Storage.prototype.getItem = function() { throw new DOMException('denied','SecurityError'); }; }''')
        target.evaluate('reloadReservations()')
        assert 'アクセスできません' in target.locator('#storage-error').inner_text()
        load_ics(target)
        open_booking(target)
        target.locator('#confirm-booking').click()
        assert 'アクセスできません' in target.locator('#booking-error').inner_text()
        assert not target.locator('#operation-status').inner_text()
    run_booking_test('STEP3 localStorageアクセス拒否', denied_storage)

    def cancel_failure(target, _):
        book(target)
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.evaluate('''() => { Storage.prototype.setItem = function() { throw new Error('denied'); }; }''')
        target.locator('#confirm-cancel').click()
        assert '保存できません' in target.locator('#cancel-error').inner_text()
        assert read_bookings(target)[0]['status'] == 'confirmed'
        assert slot(target).get_attribute('class') == 'reserved'
    run_booking_test('STEP3 キャンセル保存失敗時の予約保持', cancel_failure)

    def tabs(target, isolated):
        other = isolated.new_page()
        freeze(other)
        other.goto(url)
        book(target)
        other.wait_for_function('reservations.length === 1')
        assert other.locator('td.reserved').count() == 1
        assert '山田 花子' in other.locator('#admin-reservation-list').inner_text()
        other.locator('#reservation-list .cancel-reservation-button').click()
        other.locator('#confirm-cancel').click()
        target.wait_for_function('reservations[0].status === "cancelled"')
        assert target.locator('td.reserved').count() == 0
        assert 'キャンセル済み' in target.locator('#admin-reservation-list').inner_text()
        other.evaluate('localStorage.removeItem(BookingStorage.key)')
        target.wait_for_function('reservations.length === 0')
    run_booking_test('STEP3 実際の別タブstorageイベント・管理者更新', tabs)

    def admin_sort(target, _):
        book(target, 4)
        open_booking(target, 2)
        target.locator('#confirm-booking').click()
        target.locator('a[href="#admin"]').click()
        target.locator('#admin-view').wait_for(state='visible')
        assert '2件' in target.locator('#admin-reservation-count').inner_text()
        labels = target.locator('#admin-reservation-list strong').all_inner_texts()
        assert '10:00' in labels[0] and '11:00' in labels[1]
        assert '認証なし' in target.locator('#admin-view').inner_text()
        # 時間経過後も過去の予約が一覧に残る。
        target.clock.run_for(86400000)
        assert target.locator('#admin-reservation-list .reservation-card').count() == 2
    run_booking_test('STEP3 管理者一覧・日時順・過去予約表示', admin_sort)

    def xss_input(target, _):
        load_ics(target)
        open_booking(target)
        payload = '<img src=x onerror="window.bookingXSS=true">'
        target.locator('#customer-name').fill(payload)
        target.locator('#customer-email').fill('xss@example.com')
        target.locator('#confirm-booking').click()
        assert payload in target.locator('#reservation-list').inner_text()
        assert target.locator('#reservation-list img, #admin-reservation-list img').count() == 0
        assert target.evaluate('window.bookingXSS === undefined')
        open_booking(target, 3)
        target.locator('#customer-email').fill('<script>alert(1)</script>@example.com')
        target.locator('#confirm-booking').click()
        assert len(read_bookings(target)) == 1
        assert target.locator('#booking-error').inner_text()
        target.reload()
        assert target.evaluate('window.bookingXSS === undefined')
        assert payload in target.locator('#admin-reservation-list').inner_text()
    run_booking_test('STEP3 氏名XSS安全表示・不正メール拒否・復元時安全性', xss_input)

    def boundaries(target, _):
        result = target.evaluate('''() => {
            const d = new Date(Date.UTC(2026,5,29));
            return [0,17,18,-1].map(slot => {
                const range=Calendar.slotRange(d,slot);
                return Reservations.validRange(range.start,range.end);
            });
        }''')
        assert result == [True, True, False, False]
        assert not target.evaluate('''() => { const r=Calendar.slotRange(new Date(Date.UTC(2026,6,4)),2);return Reservations.validRange(r.start,r.end); }''')
        assert not target.evaluate('''() => { const r=Calendar.slotRange(dateAt(0),2);return Reservations.validRange(r.start+1,r.end+1); }''')
        # 17:30〜18:00は受理、翌枠と端が一致しても重複しない。
        book(target, 17)
        assert '17:30–18:00' in target.locator('#reservation-list').inner_text()
        assert slot(target, 16).locator('button').count() == 1
    run_booking_test('STEP3 営業時間・曜日・30分枠・終了境界', boundaries, 'Asia/Tokyo')

    def midnight(target, _):
        target.clock.run_for(15 * 3600000) # UTC15:00 = 東京の翌日0時
        assert target.evaluate('Calendar.today().toISOString()') == '2026-06-30T00:00:00.000Z'
        load_ics(target)
        assert slot(target).locator('button').is_disabled()
        target.evaluate('openReservationDialog(dateAt(0),2)')
        target.locator('#customer-name').fill('過去の入力')
        target.locator('#customer-email').fill('past@example.com')
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form)=>form.requestSubmit()')
        assert '過去' in target.locator('#booking-error').inner_text()
        target.locator('#dismiss-booking').click()
        # 火曜9:00は未来なので受理。
        target.locator('#calendar-body tr').nth(0).locator('td').nth(1).locator('button').click()
        target.locator('#customer-name').fill('翌日')
        target.locator('#customer-email').fill('next@example.com')
        target.locator('#confirm-booking').click()
        assert '2026/06/30' in target.locator('#reservation-list').inner_text()
    run_booking_test('STEP3 東京の日付変更・ブラウザTZ差', midnight)

    def id_fallback(target, _):
        target.evaluate('''() => { Object.defineProperty(window.crypto,'randomUUID',{value:undefined,configurable:true}); }''')
        book(target)
        assert re.fullmatch(r'[0-9a-f]{32}', read_bookings(target)[0]['id'])
    run_booking_test('STEP3 randomUUIDなしの安全なID代替', id_fallback)

    def time_recheck(target, _):
        load_ics(target)
        open_booking(target)
        target.clock.run_for(3600000) # ダイアログ中に10:00へ
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form)=>form.requestSubmit()')
        assert '開始済み' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
    run_booking_test('STEP3 ダイアログ中の時刻経過を確定時再判定', time_recheck)

    def invalid_records(target, _):
        book(target)
        saved = read_bookings(target)[0]
        bad_records = [
            [{**saved, 'start': saved['start'] + 1}],
            [{**saved, 'status': 'unknown'}],
            [{**saved, 'cancelledAt': 1}],
            [{**saved, 'createdAt': 'now'}],
            [saved, saved],
            [saved, {**saved, 'id': 'other'}],
        ]
        for records in bad_records:
            raw = json.dumps({'version': 1, 'reservations': records})
            target.evaluate('raw => localStorage.setItem(BookingStorage.key, raw)', raw)
            target.reload()
            assert '不正' in target.locator('#storage-error').inner_text()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
    run_booking_test('STEP3 保存データの時刻・状態・ID重複・枠重複検証', invalid_records)

    def pending_import(target, _):
        load_ics(target)
        open_booking(target)
        target.evaluate('''() => {
            window.NativeReader=window.FileReader;
            window.FileReader=class { readAsText() {window.readerInFlight=this;} };
            showSelectedFiles([new File(['pending'],'pending.ics')]);
        }''')
        target.wait_for_function('Boolean(window.readerInFlight)')
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form) => form.requestSubmit()')
        assert 'ICS' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
        target.evaluate(r'''async () => {
            window.FileReader=window.NativeReader;
            readerInFlight.result='BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR';
            readerInFlight.onload();
            await importQueue;
        }''')
        assert target.locator('#confirm-booking').is_enabled()
    run_booking_test('STEP3 ICS読み込み中の確定禁止・完了後解除', pending_import)

    # ブラウザプロセスを終了し、同じ永続プロフィールで再起動する。
    # テスト後はプロフィールを削除し、個人情報・保存領域を残さない。
    import tempfile
    with tempfile.TemporaryDirectory(prefix='booking-browser-') as profile:
        restart_errors = []
        try:
            persistent = p.chromium.launch_persistent_context(profile, executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'], timezone_id='America/Los_Angeles')
            target = persistent.new_page()
            target.on('pageerror', lambda error: restart_errors.append(str(error)))
            freeze(target)
            target.goto(url)
            book(target)
            saved = read_bookings(target)
            persistent.close()
            persistent = p.chromium.launch_persistent_context(profile, executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'], timezone_id='Asia/Tokyo')
            target = persistent.new_page()
            target.on('pageerror', lambda error: restart_errors.append(str(error)))
            freeze(target)
            target.goto(url)
            assert read_bookings(target) == saved
            assert slot(target).get_attribute('class') == 'reserved'
            open_booking(target, 3)
            assert target.locator('#confirm-booking').is_disabled()
            assert not restart_errors, restart_errors
            passed.append('STEP3 ブラウザ終了・再起動後の永続復元')
        except Exception as error:
            failures.append({'test': 'STEP3 ブラウザ終了・再起動後の永続復元', 'error': str(error)})
        finally:
            persistent.close()
            errors.extend(restart_errors)

    def long_name_layout(target, _):
        payload = 'A' * 100
        load_ics(target)
        open_booking(target)
        target.locator('#customer-name').fill(payload)
        target.locator('#confirm-booking').click()
        assert not target.locator('#reservation-dialog').evaluate('(e) => e.open')
        assert read_bookings(target)[0]['name'] == payload
        assert payload in target.locator('#reservation-list .name').inner_text()
        reserved = target.locator('td.reserved')
        assert reserved.inner_text() == payload
        assert reserved.get_attribute('title') == payload
        assert payload in reserved.get_attribute('aria-label')
        for width in [1440, 390]:
            target.set_viewport_size({'width': width, 'height': 900})
            for route, container in [('#booking', '#reservation-list'), ('#admin', '#admin-reservation-list')]:
                target.evaluate('(route) => { location.hash = route; }', route)
                target.wait_for_function('(hash) => location.hash === hash && !document.getElementById(hash === "#admin" ? "admin-view" : "booking-view").hidden', arg=route)
                assert target.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), (width, route)
                assert target.locator(container + ' .name').evaluate('''name => {
                    const card = name.closest('.reservation-card');
                    const bounds = card.getBoundingClientRect();
                    const text = name.getBoundingClientRect();
                    return text.left >= bounds.left && text.right <= bounds.right &&
                        card.scrollWidth <= card.clientWidth && name.scrollWidth <= name.clientWidth;
                }'''), (width, route)
            target.evaluate('location.hash = "#booking"')
            target.wait_for_function('!document.getElementById("booking-view").hidden')
            assert reserved.evaluate('''cell => {
                const style = getComputedStyle(cell);
                return style.overflowX === 'hidden' && style.textOverflow === 'ellipsis' &&
                    style.whiteSpace === 'nowrap' && cell.scrollWidth > cell.clientWidth &&
                    cell.getBoundingClientRect().right <= cell.nextElementSibling.getBoundingClientRect().left + 1;
            }'''), width
        target.reload()
        assert read_bookings(target)[0]['name'] == payload
        assert payload in target.locator('td.reserved').get_attribute('aria-label')
    run_booking_test('STEP3 長い氏名100文字・1440px/390px・カード内折返し・枠省略・完全名保持', long_name_layout)

    def repeated_clock(target, isolated):
        for _ in range(10):
            another = isolated.new_page()
            try:
                freeze(another)
                assert another.evaluate('Date.now()') == int(datetime(2026, 6, 29, tzinfo=timezone.utc).timestamp() * 1000)
            finally:
                another.close()
    run_booking_test('STEP3 時計初期化10回反復', repeated_clock)

    def cancel_dialog_overflow(target, _):
        name = 'A' * 100
        email = 'a' * 242 + '@example.com'  # 最大254文字の正常な形式
        load_ics(target)
        open_booking(target)
        target.locator('#customer-name').fill(name)
        target.locator('#customer-email').fill(email)
        target.locator('#confirm-booking').click()
        assert not target.locator('#reservation-dialog').evaluate('(e) => e.open')
        for width in [390, 1440]:
            target.set_viewport_size({'width': width, 'height': 900})
            target.locator('#reservation-list .cancel-reservation-button').click()
            dialog = target.locator('#cancel-dialog')
            assert dialog.evaluate('(e) => e.open')
            detail = target.locator('#cancel-detail')
            assert name in detail.inner_text() and email in detail.inner_text()
            assert detail.evaluate('''element => {
                const dialog = element.closest('dialog');
                const style = getComputedStyle(element);
                const range = document.createRange();
                range.selectNodeContents(element);
                const bounds = element.getBoundingClientRect();
                return style.overflowWrap === 'anywhere' && style.textOverflow !== 'ellipsis' &&
                    element.scrollWidth <= element.clientWidth && dialog.scrollWidth <= dialog.clientWidth &&
                    Array.from(range.getClientRects()).every(rect => rect.left >= bounds.left && rect.right <= bounds.right + 1);
            }'''), width
            assert target.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
            # 確認画面を閉じても予約と保存内容は変わらない。
            before = read_bookings(target)
            target.locator('#dismiss-cancel').click()
            assert not dialog.evaluate('(e) => e.open')
            assert read_bookings(target) == before
            assert before[0]['status'] == 'confirmed'
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.locator('#confirm-cancel').click()
        assert not target.locator('#cancel-dialog').evaluate('(e) => e.open')
        saved = read_bookings(target)[0]
        assert saved['status'] == 'cancelled' and saved['cancelledAt'] is not None
        assert saved['name'] == name and saved['email'] == email
        assert slot(target).locator('button').count() == 1
    run_booking_test('STEP3 キャンセル確認の長い氏名・254文字メール・390px/1440px・中止と確定', cancel_dialog_overflow)


    # STEP 4: STEP 3形式のデータを画面から検索。保存文字列の不変性も検証する。
    def seed(target, count=41):
        return target.evaluate("""count => {
          const items = [];
          for (let day = 0; items.length < count; day++) {
            const date = new Date(Date.UTC(2026, 5, 29 + day));
            if ([0, 6].includes(date.getUTCDay())) continue;
            for (let slot = 0; slot < 18 && items.length < count; slot++) {
              const i = items.length;
              items.push({id: `step3-${i}`, name: i === 0 ? '山田 花子' : `利用者${i}`,
                email: i === 0 ? 'Hanako@Example.COM' : `user${i}@example.com`,
                ...Calendar.slotRange(date, slot), status: 'confirmed', createdAt: 1, cancelledAt: null});
            }
          }
          items.push({...Calendar.slotRange(new Date(Date.UTC(2026,5,29)), 0), createdAt: 1, email: 'history@example.com', ...items[0], id: 'history', name: '履歴の人', status: 'cancelled', cancelledAt: 1782691200000});
          const raw = JSON.stringify({version: 1, reservations: items});
          localStorage.setItem(BookingStorage.key, raw);
          reloadReservations();
          return raw;
        }""", count)

    def states(target, _):
        seed(target)
        assert target.locator('#confirmed-tab').inner_text() == '確定予約（41件）'
        assert target.locator('#cancelled-tab').inner_text() == 'キャンセル履歴（1件）'
        assert target.locator('#reservation-list .reservation-card').count() == 20
        assert '履歴の人' not in target.locator('#reservation-list').inner_text()
        target.locator('#cancelled-tab').click()
        assert target.locator('#reservation-list .reservation-card').count() == 1
        assert target.locator('#reservation-list .cancel-reservation-button').count() == 0
        assert '2026/06/29' in target.locator('#reservation-list').inner_text()
        assert '09:00（日本時間）' in target.locator('#reservation-list').inner_text()
        target.locator('#cancelled-tab').press('ArrowLeft')
        assert target.locator('#confirmed-tab').get_attribute('aria-selected') == 'true'
        assert target.locator('#confirmed-tab').evaluate('(e) => e === document.activeElement')
    run_booking_test('STEP4 状態分離・タブ件数・履歴JST日時・参照専用・キーボード', states)

    for query, expected in [('山田', 1), (' Hanako@Example.COM ', 1), ('HANAKO', 1), ('user1@', 1), ('存在しない', 0), ('   ', 41)]:
        def search(target, _, query=query, expected=expected):
            raw = seed(target)
            target.locator('#booking-search').fill(query)
            assert f'全{expected}件中' in target.locator('#booking-range').inner_text()
            if expected == 0:
                assert '一致する予約はありません' in target.locator('#reservation-list').inner_text()
                assert target.locator('#booking-previous').is_disabled()
                assert target.locator('#booking-next').is_disabled()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        run_booking_test(f'STEP4 部分一致・空白・大文字小文字・ゼロ件検索 {query!r}', search)

    def dates(target, _):
        seed(target)
        target.locator('#booking-date').fill('2026-06-30')
        assert '全18件中' in target.locator('#booking-range').inner_text()
        target.locator('#booking-search').fill('user2')
        assert '全10件中' in target.locator('#booking-range').inner_text()
        target.locator('#booking-clear-date').click()
        assert target.locator('#booking-date').input_value() == ''
        assert '全11件中' in target.locator('#booking-range').inner_text()
        target.locator('#booking-search').fill('')
        target.locator('#cancelled-tab').click()
        target.locator('#booking-date').fill('2026-06-29')
        assert '全1件中' in target.locator('#booking-range').inner_text()
        target.locator('#booking-date').fill('2026-06-30')
        assert '全0件中' in target.locator('#booking-range').inner_text()
        # JST日付境界を米国TZのブラウザ内で検証
        assert target.evaluate("ReservationList.dateKey(Date.parse('2026-06-28T15:00:00Z'))") == '2026-06-29'
    run_booking_test('STEP4 予約日・複合検索・日付クリア・履歴の元予約日・JST境界', dates)

    for count in [0, 20, 21, 40, 41]:
        def pagination(target, _, count=count):
            seed(target, count)
            pages = max(1, (count + 19) // 20)
            assert target.locator('#booking-page').inner_text() == f'1 / {pages}ページ'
            assert target.locator('#booking-previous').is_disabled()
            for number in range(1, pages + 1):
                assert target.locator('#reservation-list .reservation-card').count() == min(20, count - (number - 1) * 20)
                assert target.locator('#booking-page').inner_text() == f'{number} / {pages}ページ'
                if number < pages:
                    target.locator('#booking-next').click()
            assert target.locator('#booking-next').is_disabled()
            if pages > 1:
                target.locator('#booking-previous').click()
                assert target.locator('#booking-page').inner_text() == f'{pages-1} / {pages}ページ'
        run_booking_test(f'STEP4 ページ境界 {count}件', pagination)

    # 既存の境界テストに加え、画面の実データと表示範囲を独立した期待値で照合。
    for boundary_count in [20, 21, 40, 41]:
        for view in ['booking', 'admin']:
            def page_contents(target, _, count=boundary_count, view=view):
                seed(target, count)
                raw = target.evaluate('''() => {
                    const reversed = BookingStorage.read()
                        .filter(item => item.status === 'confirmed').reverse();
                    BookingStorage.write(reversed);
                    reloadReservations();
                    return localStorage.getItem(BookingStorage.key);
                }''')
                saved = json.loads(raw)['reservations']
                assert [item['id'] for item in saved] == [f'step3-{i}' for i in reversed(range(count))]
                target.evaluate('(hash) => { location.hash = hash; }', '#admin' if view == 'admin' else '#booking')
                target.locator('#admin-view' if view == 'admin' else '#booking-view').wait_for(state='visible')
                container = '#admin-reservation-list' if view == 'admin' else '#reservation-list'
                pages = (count + 19) // 20
                expected_names = ['山田 花子 様'] + [f'利用者{i} 様' for i in range(1, count)]
                seen = []
                assert target.locator(f'#{view}-previous').is_disabled()
                for number in range(1, pages + 1):
                    first = (number - 1) * 20
                    last = min(number * 20, count)
                    names = target.locator(container + ' .name').all_text_contents()
                    assert names == expected_names[first:last], (view, count, number, names)
                    assert target.locator(f'#{view}-range').inner_text() == f'全{count}件中 {first + 1}〜{last}件を表示'
                    assert target.locator(f'#{view}-page').inner_text() == f'{number} / {pages}ページ'
                    seen.extend(names)
                    if number < pages:
                        assert target.locator(f'#{view}-next').is_enabled()
                        target.locator(f'#{view}-next').click()
                assert seen == expected_names  # 全予約が日時順で表示され、欠落しない。
                assert len(seen) == len(set(seen)) == count  # ページ間の重複なし。
                assert target.locator(f'#{view}-next').is_disabled()
                if pages > 1:
                    target.locator(f'#{view}-previous').click()
                    first = (pages - 2) * 20
                    assert target.locator(container + ' .name').all_text_contents() == expected_names[first:first + 20]
                    assert target.locator(f'#{view}-range').inner_text() == f'全{count}件中 {first + 1}〜{first + 20}件を表示'
                assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
                assert read_bookings(target) == saved
            run_booking_test(f'STEP4 逆順保存・表示内容/範囲・重複/欠落なし {view} {boundary_count}件', page_contents)

    for view in ['booking', 'admin']:
        def history_dates(target, _, view=view):
            seed(target, 1)
            raw = target.evaluate('''() => {
                const items = BookingStorage.read();
                const history = items.find(item => item.status === 'cancelled');
                // JST 6/30 00:00は米国では6/29。ブラウザTZでの誤表示も検出する。
                history.cancelledAt = Date.parse('2026-06-29T15:00:00Z');
                BookingStorage.write(items);
                reloadReservations();
                return localStorage.getItem(BookingStorage.key);
            }''')
            history = next(item for item in json.loads(raw)['reservations'] if item['status'] == 'cancelled')
            jst = timezone(timedelta(hours=9))
            assert datetime.fromtimestamp(history['start'] / 1000, jst).date().isoformat() == '2026-06-29'
            assert datetime.fromtimestamp(history['cancelledAt'] / 1000, jst).date().isoformat() == '2026-06-30'
            target.evaluate('(hash) => { location.hash = hash; }', '#admin' if view == 'admin' else '#booking')
            target.locator('#admin-view' if view == 'admin' else '#booking-view').wait_for(state='visible')
            if view == 'admin':
                target.locator('#admin-status').select_option('cancelled')
            else:
                target.locator('#cancelled-tab').click()
            container = '#admin-reservation-list' if view == 'admin' else '#reservation-list'
            target.locator(f'#{view}-date').fill('2026-06-29')
            assert target.locator(container + ' .name').all_text_contents() == ['履歴の人 様']
            assert 'キャンセル日時：2026/06/30(火) 00:00（日本時間）' in target.locator(container).inner_text()
            target.locator(f'#{view}-search').fill('履歴')
            assert target.locator(container + ' .name').all_text_contents() == ['履歴の人 様']
            target.locator(f'#{view}-date').fill('2026-06-30')
            assert target.locator(container + ' .reservation-card').count() == 0
            assert '検索条件に一致する予約はありません' in target.locator(container).inner_text()
            assert target.locator(f'#{view}-range').inner_text() == '全0件中 0〜0件を表示'
            target.locator(f'#{view}-date').fill('2026-06-29')
            assert target.locator(container + ' .name').all_text_contents() == ['履歴の人 様']
            target.locator(f'#{view}-search').fill('山田')
            assert target.locator(container + ' .reservation-card').count() == 0
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        run_booking_test(f'STEP4 元予約日6/29・取消日6/30・氏名複合検索・JST {view}', history_dates)

    def reset(target, _):
        seed(target)
        target.locator('#booking-next').click()
        target.locator('#booking-search').fill('user')
        assert target.locator('#booking-page').inner_text().startswith('1 /')
        target.locator('#booking-next').click()
        target.locator('#booking-date').fill('2026-06-30')
        assert target.locator('#booking-page').inner_text().startswith('1 /')
        target.locator('#booking-clear-date').click()
        target.locator('#booking-next').click()
        target.locator('#cancelled-tab').click()
        assert target.locator('#booking-page').inner_text() == '1 / 1ページ'
    run_booking_test('STEP4 検索・日付・タブ変更でページリセット', reset)

    def update(target, _):
        seed(target, 21)
        target.locator('#booking-next').click()
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.locator('#confirm-cancel').click()
        assert target.locator('#booking-page').inner_text() == '1 / 1ページ'
        assert target.locator('#confirmed-tab').inner_text() == '確定予約（20件）'
        assert target.locator('#cancelled-tab').inner_text() == 'キャンセル履歴（2件）'
        target.locator('#cancelled-tab').click()
        assert target.locator('#reservation-list .reservation-card').count() == 2
    run_booking_test('STEP4 キャンセル後の件数・ページ縮小補正', update)

    def admin_filters(target, _):
        seed(target)
        target.goto(url + '#admin')
        assert '全42件（確定 41件・キャンセル 1件）' in target.locator('#admin-reservation-count').inner_text()
        assert target.locator('#admin-reservation-list .reservation-card').count() == 20
        target.locator('#admin-next').click()
        assert target.locator('#admin-page').inner_text() == '2 / 3ページ'
        target.locator('#admin-status').select_option('cancelled')
        assert target.locator('#admin-page').inner_text() == '1 / 1ページ'
        assert target.locator('#admin-reservation-list .reservation-card').count() == 1
        target.locator('#admin-status').select_option('confirmed')
        target.locator('#admin-search').fill(' HANAKO ')
        target.locator('#admin-date').fill('2026-06-29')
        assert '全1件中' in target.locator('#admin-range').inner_text()
        assert target.locator('#admin-reservation-list button').count() == 0
        target.locator('#admin-status').select_option('all')
        target.locator('#admin-search').fill('')
        target.locator('#admin-clear-date').click()
        assert '全42件中' in target.locator('#admin-range').inner_text()
    run_booking_test('STEP4 管理者状態別・検索・日付・ページ・全件数', admin_filters)

    def compatibility(target, _):
        raw = seed(target)
        original = read_bookings(target)
        before = target.evaluate('JSON.stringify(reservations)')
        target.evaluate("ReservationList.select(reservations, {query: 'user', page: 2})")
        assert target.evaluate('JSON.stringify(reservations)') == before
        target.reload()
        assert read_bookings(target) == original
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        target.locator('#cancelled-tab').click()
        assert '履歴の人' in target.locator('#reservation-list').inner_text()
    run_booking_test('STEP4 STEP3形式互換・再読み込み・配列/保存の非破壊性', compatibility)

    def layouts(target, _):
        seed(target)
        payload = '<img src=x onerror=window.listXSS=true>'
        target.evaluate("""payload => {
          reservations[0].name = payload;
          reservations[0].email = 'a'.repeat(64) + '@' + 'b'.repeat(63) + '.' + 'c'.repeat(63) + '.' + 'd'.repeat(60);
          reservations[1].name = '名'.repeat(100);
          renderReservations();
        }""", payload)
        for width in [1440, 390]:
            target.set_viewport_size({'width': width, 'height': 1000})
            for route in ['#booking', '#admin']:
                target.goto(url + route)
                target.wait_for_function("document.getElementById(location.hash === '#admin' ? 'admin-view' : 'booking-view').hidden === false")
                assert target.evaluate('document.documentElement.scrollWidth <= innerWidth')
                container = '#admin-reservation-list' if route == '#admin' else '#reservation-list'
                assert payload in target.locator(container).inner_text()
                assert target.locator(container + ' img').count() == 0
                assert target.evaluate('window.listXSS === undefined')
                assert target.locator(container + ' .email').first.evaluate('(e) => e.scrollWidth <= e.clientWidth')
                target.locator(container).scroll_into_view_if_needed()
                if os.environ.get('TEST_ARTIFACT_DIR'):
                    artifacts = Path(os.environ['TEST_ARTIFACT_DIR'])
                    artifacts.mkdir(parents=True, exist_ok=True)
                    target.screenshot(path=str(artifacts / f'step4-{width}-{route[1:]}.png'), full_page=True)
        target.goto(url + '#booking')
        target.locator('#booking-search').fill(payload)
        assert '全1件中' in target.locator('#booking-range').inner_text()
    run_booking_test('STEP4 長い氏名/メール・XSS・1440px/390px・両画面横幅', layouts)


    # STEP 5: 登録ボタンの状態と日時変更。待機は読み込み・DOM・storage反映で同期する。
    def start_change(target, index=4):
        target.locator('#reservation-list .reschedule-button').first.click()
        assert target.locator('#reschedule-mode').is_visible()
        slot(target, index).locator('button').click()
        assert target.locator('#reschedule-dialog').evaluate('(e) => e.open')

    def rejected_change(target, **values):
        # 呼び出し引数でICS状態を偽装せず、現在の画面と状態から確認トークンを取得する。
        result = target.evaluate("""values => {
          if (values.events) values.events.forEach((event, i) => importedEvents.set(`reject-${i}`, event));
          if (values.icsStatus === 'unloaded') document.getElementById('clear-files').click();
          if (!rescheduleSnapshot) startReschedule(reservations[0].id);
          if (!document.getElementById('reschedule-dialog').open) openReservationDialog(dateAt(0),4);
          const range = { ...rescheduleRange, ...values };
          rescheduleRange = {start:range.start,end:range.end};
          try {
            Reservations.reschedule({snapshot: reservations[0], ...rescheduleRange, ...bookingContext('reschedule')});
            return '';
          } catch (error) { return error.message; }
        }""", values)
        assert result, values
        return result

    def ics_states(target, _):
        open_booking(target)
        assert target.locator('#confirm-booking').is_disabled()
        assert '未読み込み' in target.locator('#booking-hint').inner_text()
        target.locator('#dismiss-booking').click()
        load_ics(target, 'bad ICS', 'bad.ics')
        open_booking(target)
        assert target.locator('#confirm-booking').is_disabled()
        assert 'エラー' in target.locator('#booking-hint').inner_text()
        assert '予定を確認できませんでした' in target.locator('#ics-state').inner_text()
        # ダイアログが開いた状態でも非同期状態の変更が反映される。
        target.evaluate(r"showSelectedFiles([new File(['BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n'], 'ok.ics')])")
        target.evaluate('async () => { await importQueue; }')
        assert target.locator('#confirm-booking').is_enabled()
        assert '読み込み成功' in target.locator('#booking-hint').inner_text()
        target.evaluate("showSelectedFiles([new File(['bad'], 'bad-again.ics')])")
        target.evaluate('async () => { await importQueue; }')
        assert target.locator('#confirm-booking').is_disabled()
        assert target.evaluate('importedFiles.size') == 1
        target.locator('#dismiss-booking').click()
        target.locator('#clear-files').click()
        open_booking(target)
        assert target.locator('#confirm-booking').is_disabled()
        assert '未読み込み' in target.locator('#booking-hint').inner_text()
    run_booking_test('STEP5 ICS未読込・エラー・正常復帰・既存成功後失敗・クリアの案内', ics_states)

    def pending_states(target, _):
        load_ics(target)
        open_booking(target)
        target.evaluate("""() => {
            window.NativeReader = FileReader;
            window.FileReader = class {readAsText() { window.step5Reader = this; }};
            showSelectedFiles([new File(['pending'], 'pending.ics')]);
        }""")
        target.wait_for_function('Boolean(window.step5Reader)')
        assert target.locator('#confirm-booking').is_disabled()
        assert '読み込み中' in target.locator('#booking-hint').inner_text()
        target.evaluate(r"""async () => {
            step5Reader.result = 'BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n';
            step5Reader.onload(); await importQueue; window.FileReader = NativeReader;
        }""")
        assert target.locator('#confirm-booking').is_enabled()
        # 開いたダイアログを保持したままクリア（画面ではモーダルのため背後は操作不可）。
        target.evaluate("document.getElementById('clear-files').click()")
        assert target.locator('#confirm-booking').is_disabled()
        assert '未読み込み' in target.locator('#booking-hint').inner_text()
    run_booking_test('STEP5 ダイアログ中のICS保留・完了・クリアでボタン/理由更新', pending_states)

    for count in [16, 20]:
        def more_bookings(target, _, count=count):
            seed(target, count)
            target.evaluate("""() => {
                const current = BookingStorage.read().filter(item => item.status === 'confirmed');
                const history = {...current[0], status: 'cancelled', cancelledAt: Date.now()};
                BookingStorage.write([...current, ...Array.from({length: 7}, (_, i) => ({...history, id: `cancel-${i}`}))]);
                reloadReservations();
            }""")
            load_ics(target)
            # 既存予約がない火曜17:30を画面で選択する。
            target.locator('#calendar-body tr').nth(17).locator('td').nth(1).locator('button').click()
            target.locator('#customer-name').fill('追加の予約')
            target.locator('#customer-email').fill('new@example.com')
            assert target.locator('#confirm-booking').is_enabled()
            target.locator('#confirm-booking').click()
            data = read_bookings(target)
            assert len([item for item in data if item['status'] == 'confirmed']) == count + 1
            assert len([item for item in data if item['status'] == 'cancelled']) == 7
            assert not target.locator('#reservation-dialog').evaluate('(e) => e.open')
        run_booking_test(f'STEP5 キャンセル7件を保持し確定{count+1}件目を登録', more_bookings)

    def changed(target, _):
        book(target)
        before = read_bookings(target)[0]
        start_change(target)
        assert '10:00' in target.locator('#reschedule-before').inner_text()
        assert '11:00' in target.locator('#reschedule-after').inner_text()
        assert target.locator('#confirm-reschedule').is_enabled()
        target.locator('#confirm-reschedule').click()
        after = read_bookings(target)[0]
        assert after['start'] - before['start'] == 3600000
        assert after['end'] - after['start'] == 1800000
        for key in ['id', 'name', 'email', 'createdAt', 'status', 'cancelledAt']:
            assert after[key] == before[key]
        assert slot(target, 2).locator('button').count() == 1
        assert slot(target, 4).get_attribute('class') == 'reserved'
        assert '11:00' in target.locator('#reservation-list strong').inner_text()
        assert '11:00' in target.locator('#admin-reservation-list strong').inner_text()
        assert '変更し、保存しました' in target.locator('#operation-status').inner_text()
        target.reload()
        assert read_bookings(target)[0] == after
        assert slot(target, 4).get_attribute('class') == 'reserved'
    run_booking_test('STEP5 日時変更・ID/個人情報維持・新旧枠・管理者・再読込復元', changed)

    def same_slot(target, _):
        book(target)
        start_change(target, 2)
        assert target.locator('#confirm-reschedule').is_disabled()
        assert '同じ日時' in target.locator('#reschedule-hint').inner_text()
        item = read_bookings(target)[0]
        assert '同じ日時' in rejected_change(target, start=item['start'], end=item['end'])
        target.locator('#dismiss-reschedule').click()
        assert target.locator('#reschedule-mode').is_hidden()
    run_booking_test('STEP5 自身を除外・同じ日時は不要・中止で元予約保持', same_slot)

    for case in ['ICS', 'other', 'past', 'invalid', 'cancelled', 'unloaded']:
        def reject_destination(target, _, case=case):
            book(target)
            raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
            values = {}
            if case == 'ICS':
                values['events'] = [{'start': 1782698400000, 'end': 1782700200000, 'status': 'CONFIRMED'}] # 6/29 11:00 JST
            elif case == 'other':
                target.evaluate("""() => {
                    BookingStorage.write([...reservations, {...reservations[0], id: 'other', ...Calendar.slotRange(displayedMonday, 4)}]); reloadReservations();
                }""")
                raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
            elif case == 'past':
                values.update(start=1782432000000, end=1782433800000) # 6/26 09:00 JST
            elif case == 'invalid':
                values.update(start=1782698400001, end=1782700200001)
            elif case == 'cancelled':
                target.evaluate('reservations = Reservations.cancel(reservations[0].id); renderAll()')
                raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
                assert target.locator('#reservation-list .reschedule-button').count() == 0
                message = target.evaluate("""() => { try {Reservations.reschedule({snapshot:reservations[0],...Calendar.slotRange(displayedMonday,4)});return '';}catch(e){return e.message;} }""")
                assert 'キャンセル済み' in message
                assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
                return
            else:
                values['icsStatus'] = 'unloaded'
            rejected_change(target, **values)
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
            if case == 'other':
                target.locator('#dismiss-reschedule').click()
                target.locator('#reservation-list .reschedule-button').first.click()
                assert slot(target, 4).locator('button').count() == 0
        run_booking_test(f'STEP5 変更拒否・保存不変 {case}', reject_destination)

    def save_failure(target, _):
        book(target)
        original = read_bookings(target)
        start_change(target)
        target.evaluate("() => { Storage.prototype.setItem = () => { throw Error('quota'); }; }")
        target.locator('#confirm-reschedule').click()
        assert '保存できません' in target.locator('#reschedule-error').inner_text()
        assert read_bookings(target) == original
        assert not target.locator('#operation-status').inner_text()
        assert target.locator('#reschedule-dialog').evaluate('(e) => e.open')
    run_booking_test('STEP5 変更の保存失敗時に元データ保護・成功表示なし', save_failure)

    for operation in ['change', 'cancel']:
        def stale(target, context, operation=operation):
            book(target)
            start_change(target)
            other = context.new_page()
            freeze(other)
            other.goto(url)
            if operation == 'cancel':
                other.evaluate('Reservations.cancel(reservations[0].id)')
            else:
                start_change(other, 6)
                other.locator('#reschedule-external-ack').check()
                other.locator('#confirm-reschedule').click()
            target.wait_for_function('!Reservations.unchanged(reservations[0], rescheduleSnapshot)')
            assert target.locator('#confirm-reschedule').is_disabled()
            assert '別タブ' in target.locator('#reschedule-hint').inner_text()
            raw = other.evaluate('localStorage.getItem(BookingStorage.key)')
            # disabled制御を迂回しても保存前の再読込で古い上書きを拒否。
            message = target.evaluate("""() => { try {
                Reservations.reschedule({snapshot: rescheduleSnapshot, ...rescheduleRange, ...bookingContext('reschedule')}); return '';
            } catch(e) {return e.message;} }""")
            assert message
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        run_booking_test(f'STEP5 別タブ{operation}検出・古いsnapshotの上書き拒否', stale)

    def recheck(target, _):
        book(target)
        start_change(target)
        target.evaluate("""() => importedEvents.set('late', {...rescheduleRange, uid:'late', status:'CONFIRMED', summary:'後から予定'})""")
        target.locator('#confirm-reschedule').click()
        assert 'ICS予定' in target.locator('#reschedule-error').inner_text()
        assert '10:00' in target.locator('#reservation-list').inner_text()
        target.evaluate('importedEvents.clear()')
        target.clock.run_for(7200000)
        assert target.locator('#confirm-reschedule').is_disabled()
        target.locator('#confirm-reschedule').dispatch_event('click')
        assert '過去' in target.locator('#reschedule-error').inner_text()
    run_booking_test('STEP5 変更確定直前のICSと時刻の再判定', recheck)

    def list_update(target, _):
        seed(target, 21)
        load_ics(target)
        target.locator('#booking-date').fill('2026-06-30')
        target.locator('#booking-search').fill('user20')
        target.locator('#reservation-list .reschedule-button').click()
        target.locator('#calendar-body tr').nth(0).locator('td').nth(2).locator('button').click()
        target.locator('#confirm-reschedule').click()
        assert '全0件中' in target.locator('#booking-range').inner_text()
        assert target.locator('#confirmed-tab').inner_text() == '確定予約（21件）'
        target.locator('#booking-clear-date').click()
        assert '2026/07/01' in target.locator('#reservation-list').inner_text()
        assert target.locator('#booking-page').inner_text() == '1 / 1ページ'
        target.locator('#booking-search').fill('')
        target.locator('#booking-next').click()
        assert '利用者20' in target.locator('#reservation-list').inner_text()
    run_booking_test('STEP5 日時変更後の検索・件数・表示順・ページへの反映', list_update)

    def change_layout(target, _):
        book(target)
        name = '<img src=x onerror=window.step5XSS=true>' + 'A' * 55
        email = 'a' * 64 + '@' + 'b' * 63 + '.' + 'c' * 63 + '.' + 'd' * 60
        target.evaluate("""values => { reservations[0].name=values[0]; reservations[0].email=values[1]; BookingStorage.write(reservations); renderAll(); }""", [name, email])
        for width in [1440, 390]:
            target.set_viewport_size({'width':width, 'height':1000})
            start_change(target)
            assert name in target.locator('#reschedule-before').inner_text()
            assert email in target.locator('#reschedule-before').inner_text()
            assert target.locator('#reschedule-dialog img').count() == 0
            assert target.evaluate('window.step5XSS === undefined')
            assert target.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert target.locator('#reschedule-dialog').evaluate('(e) => e.scrollWidth <= e.clientWidth')
            assert target.locator('#reschedule-before').evaluate('(e) => e.scrollWidth <= e.clientWidth')
            if os.environ.get('TEST_ARTIFACT_DIR'):
                target.screenshot(path=str(Path(os.environ['TEST_ARTIFACT_DIR']) / f'step5-change-{width}.png'))
            target.locator('#dismiss-reschedule').click()
            assert target.locator('#reschedule-mode').is_hidden()
        start_change(target)
        target.locator('#confirm-reschedule').focus()
        target.locator('#confirm-reschedule').press('Enter')
        assert not target.locator('#reschedule-dialog').evaluate('(e) => e.open')
        assert read_bookings(target)[0]['name'] == name
    run_booking_test('STEP5 長文・XSS・1440px/390pxの変更画面とキーボード確定', change_layout)


    def change_ics_state(target, _):
        book(target)
        start_change(target)
        target.evaluate("showSelectedFiles([new File(['bad'], 'bad.ics')])")
        target.evaluate('async () => { await importQueue; }')
        assert target.locator('#confirm-reschedule').is_disabled()
        assert 'エラー' in target.locator('#reschedule-hint').inner_text()
        target.evaluate(r"showSelectedFiles([new File(['BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR'], 'ok.ics')])")
        target.evaluate('async () => { await importQueue; }')
        assert target.locator('#confirm-reschedule').is_enabled()
        target.evaluate("document.getElementById('clear-files').click()")
        assert target.locator('#confirm-reschedule').is_disabled()
        assert '未読み込み' in target.locator('#reschedule-hint').inner_text()
        assert '10:00' in target.locator('#reservation-list').inner_text()
    run_booking_test('STEP5 変更確認中のICSエラー・正常復帰・クリア', change_ics_state)

    def clear_pending(target, _):
        load_ics(target)
        open_booking(target)
        target.evaluate("""() => {
            window.NativeReader = FileReader;
            window.FileReader = class { readAsText() { window.oldStep5Reader = this; } };
            showSelectedFiles([new File(['old'], 'old.ics')]);
        }""")
        target.wait_for_function('Boolean(window.oldStep5Reader)')
        target.evaluate("""() => {
            document.getElementById('clear-files').click();
            window.FileReader = NativeReader;
            showSelectedFiles([new File(['bad'], 'new-bad.ics')]);
        }""")
        assert target.locator('#confirm-booking').is_disabled()
        target.evaluate(r"""async () => {
            oldStep5Reader.result = 'BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR';
            oldStep5Reader.onload(); await importQueue;
        }""")
        assert target.evaluate('pendingImports') == 0
        assert target.evaluate('importedFiles.size') == 0
        assert target.locator('#confirm-booking').is_disabled()
        assert 'エラー' in target.locator('#booking-hint').inner_text()
    run_booking_test('STEP5 読み込み途中クリア・古い完了・後続エラーが状態を壊さない', clear_pending)

    def change_protection(target, _):
        seed(target, 1)
        load_ics(target)
        before = read_bookings(target)
        start_change(target)
        target.locator('#confirm-reschedule').click()
        after = read_bookings(target)
        assert after[1] == before[1]  # キャンセル履歴は一切変更しない。
        assert set(after[0]) == set(before[0])
        assert target.evaluate('JSON.parse(localStorage.getItem(BookingStorage.key)).version') == 1
        assert len(after) == len(before)
    run_booking_test('STEP5 STEP3/4形式・監査フィールド追加なし・キャンセル履歴保持', change_protection)

    def late_booking(target, _):
        book(target)
        start_change(target)
        target.evaluate("""() => {
            BookingStorage.write([...reservations, {...reservations[0], id:'late-booking', ...rescheduleRange}]);
        }""")
        raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.locator('#confirm-reschedule').click()
        assert '予約がある' in target.locator('#reschedule-error').inner_text()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
    run_booking_test('STEP5 変更確定直前の他予約を再読込して拒否', late_booking)

    def corrupt_change(target, _):
        book(target)
        start_change(target)
        target.evaluate("localStorage.setItem(BookingStorage.key, 'invalid')")
        target.locator('#confirm-reschedule').click()
        assert '不正' in target.locator('#reschedule-error').inner_text()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == 'invalid'
        assert not target.locator('#operation-status').inner_text()
    run_booking_test('STEP5 変更時の不正保存データを上書きしない', corrupt_change)

    def blocked_calendar(target, _):
        book(target)
        load_ics(target, event('blocked-change', start='20260629T110000', end='20260629T113000'))
        target.locator('#reservation-list .reschedule-button').click()
        assert slot(target, 4).get_attribute('class') == 'busy'
        assert slot(target, 4).locator('button').count() == 0
        # 日付を過去へ移して変更モードでは空き枠ボタンも無効。
        target.locator('#previous-week').click()
        assert target.locator('#calendar-body td button:enabled').count() == 0
        target.locator('#stop-reschedule').click()
        assert read_bookings(target)[0]['status'] == 'confirmed'
    run_booking_test('STEP5 変更カレンダーのICS枠・過去枠は選択不可', blocked_calendar)


    # STEP 5レビュー修正: 再描画後のフォーカスと読み込み世代の独立性。
    def assert_focus(target, selector):
        assert target.locator(selector).evaluate('(e) => e === document.activeElement && e.getClientRects().length > 0')

    for action in ['stop', 'dismiss', 'escape', 'success']:
        def restored_focus(target, _, action=action):
            book(target)
            raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
            identity = read_bookings(target)[0]['id']
            if action == 'stop':
                target.locator('#reservation-list .reschedule-button').press('Enter')
                target.locator('#stop-reschedule').press('Enter')
            else:
                start_change(target)
                if action == 'escape':
                    target.locator('#reschedule-dialog').press('Escape')
                else:
                    target.locator('#confirm-reschedule' if action == 'success' else '#dismiss-reschedule').press('Enter')
            assert target.locator('#reschedule-mode').is_hidden()
            assert not target.locator('#reschedule-dialog').evaluate('(e) => e.open')
            assert_focus(target, '#reservation-list .reschedule-button')
            assert target.locator('#reservation-list .reschedule-button').get_attribute('data-reservation-id') == identity
            if action != 'success':
                assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
            target.locator('#reservation-list .reschedule-button').press('Tab')
            assert_focus(target, '#reservation-list .cancel-reservation-button')
        run_booking_test(f'STEP5修正 キーボード{action}後に対象カードへフォーカス復元', restored_focus)

    def filtered_focus(target, _):
        book(target)
        target.locator('#booking-date').fill('2026-06-29')
        target.locator('#reservation-list .reschedule-button').press('Enter')
        target.locator('#calendar-body tr').nth(4).locator('td').nth(1).locator('button').click()
        target.locator('#confirm-reschedule').press('Enter')
        assert target.locator('#reservation-list .reschedule-button').count() == 0
        assert '全0件中' in target.locator('#booking-range').inner_text()
        assert_focus(target, '#reservations-heading')
        target.locator('#reservations-heading').press('Tab')
        assert_focus(target, '#confirmed-tab')
    run_booking_test('STEP5修正 変更後に日付検索から消えたら一覧見出しへフォーカス', filtered_focus)

    def page_focus(target, _):
        seed(target, 21)
        target.evaluate("""() => {
            const items = BookingStorage.read();
            Object.assign(items[16], Calendar.slotRange(new Date(Date.UTC(2026, 6, 1)), 0));
            BookingStorage.write(items); reloadReservations();
        }""")
        load_ics(target)
        target.locator('#booking-next').click()
        target.locator('#reservation-list .reschedule-button').press('Enter')
        target.locator('#calendar-body tr').nth(16).locator('td').nth(0).locator('button').click()
        target.locator('#confirm-reschedule').press('Enter')
        # 最終ページの予約を空けておいた早い日時へ移す。非表示カードを追わない。
        assert target.locator('#booking-page').inner_text() == '2 / 2ページ'
        assert_focus(target, '#reservations-heading')
    run_booking_test('STEP5修正 並び替えで別ページへ移ったカードのフォーカス代替', page_focus)

    for delayed in ['load', 'error']:
        def clear_independent(target, _, delayed=delayed):
            load_ics(target)
            open_booking(target)
            raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
            target.evaluate("""() => {
                window.NativeReader = FileReader;
                window.readTasks = [];
                window.FileReader = class {
                    readAsText(file) {this.file = file; readTasks.push(this);}
                    abort() {this.aborted = true; this.onabort();}
                };
                showSelectedFiles([new File(['old'], 'old.ics'), new File(['skip'], 'skip.ics')]);
                window.oldQueue = importQueue;
            }""")
            target.wait_for_function('readTasks.length === 1')
            assert target.locator('#confirm-booking').is_disabled()
            target.evaluate("""() => {
                document.getElementById('clear-files').click();
                showSelectedFiles([new File(['first'], 'first.ics'), new File(['second'], 'second.ics')]);
            }""")
            # 古いonload/onerrorを通知する前に、新世代のFileReaderが開始する。
            target.wait_for_function('readTasks.length === 2')
            assert target.evaluate('readTasks[0].aborted === true')
            assert target.evaluate('readTasks.map(task => task.file.name)') == ['old.ics', 'first.ics']
            assert target.locator('#confirm-booking').is_disabled()
            target.evaluate("""delayed => {
                if (delayed === 'load') {readTasks[0].result='invalid stale ICS'; readTasks[0].onload();}
                else readTasks[0].onerror();
            }""", delayed)
            assert target.evaluate('pendingImports') == 1
            assert target.locator('#confirm-booking').is_disabled()
            target.evaluate('source => {readTasks[1].result=source; readTasks[1].onload();}', event('same', start='20260701T100000', end='20260701T103000'))
            target.wait_for_function('readTasks.length === 3')
            assert target.locator('#confirm-booking').is_disabled()
            target.evaluate('source => {readTasks[2].result=source; readTasks[2].onload();}', event('same', start='20260701T140000', end='20260701T143000'))
            target.evaluate('async () => {await importQueue; await oldQueue;}')
            assert target.evaluate('[...importedFiles.keys()]') == ['first.ics', 'second.ics']
            assert target.evaluate('importedEvents.size') == 1
            assert target.evaluate('importedEvents.get("same").start') == int(datetime(2026, 7, 1, 5, tzinfo=timezone.utc).timestamp() * 1000)
            assert target.locator('#confirm-booking').is_enabled()
            assert '読み込み成功' in target.locator('#booking-hint').inner_text()
            before = target.evaluate('JSON.stringify({events:[...importedEvents],files:[...importedFiles],pending:pendingImports})')
            target.evaluate("""() => {
                readTasks[0].onerror(); readTasks[0].result='stale'; readTasks[0].onload(); window.FileReader=NativeReader;
            }""")
            assert target.evaluate('JSON.stringify({events:[...importedEvents],files:[...importedFiles],pending:pendingImports})') == before
            assert target.locator('#confirm-booking').is_enabled()
            assert not target.locator('#import-error').inner_text()
            assert target.evaluate('activeReads.size') == 0
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        run_booking_test(f'STEP5修正 クリア直後の独立読込・abort・旧{delayed}・複数ファイル/UID・状態保護', clear_independent)

    def ui_labels(target, _):
        load_ics(target)
        open_booking(target)
        raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
        assert target.locator('#dismiss-booking').inner_text() == '入力をやめる'
        assert target.locator('.close-button').get_attribute('aria-label') == '入力をやめる'
        assert target.locator('#confirm-booking').inner_text() == '予約を確定する'
        target.locator('#dismiss-booking').press('Enter')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        open_booking(target)
        target.locator('#reservation-dialog').press('Escape')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        open_booking(target)
        target.locator('.close-button').press('Enter')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        book(target)
        raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
        start_change(target)
        assert target.locator('#dismiss-reschedule').inner_text() == '変更をやめる'
        assert target.locator('#stop-reschedule').inner_text() == '変更をやめる'
        assert target.locator('#confirm-reschedule').inner_text() == '変更を確定する'
        target.locator('#dismiss-reschedule').press('Enter')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        target.locator('#reservation-list .cancel-reservation-button').press('Enter')
        assert target.locator('#dismiss-cancel').inner_text() == '戻る'
        assert target.locator('#confirm-cancel').inner_text() == 'キャンセルを確定する'
        target.locator('#dismiss-cancel').press('Enter')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        target.locator('#reservation-list .cancel-reservation-button').press('Enter')
        target.locator('#cancel-dialog').press('Escape')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
    run_booking_test('STEP5修正 UI文言・×・Escape・中止操作の保存不変', ui_labels)


    # STEP 6: 未読み込みの明示同意と、読み込み中/エラーを区別する。
    def optional_book(target, index=2):
        open_booking(target, index)
        assert target.locator('#booking-external-warning').is_visible()
        target.locator('#booking-external-ack').check()
        assert target.locator('#confirm-booking').is_enabled()
        target.locator('#confirm-booking').click()
        assert not target.locator('#reservation-dialog').evaluate('(e) => e.open')

    def optional_registration(target, _):
        assert '保存済み予約のみ' in target.locator('#ics-state').inner_text()
        assert '重複する可能性' in target.locator('#ics-state').inner_text()
        open_booking(target)
        assert '確認チェックが必要' in target.locator('#booking-hint').inner_text()
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-form').evaluate('(form) => form.requestSubmit()')
        assert '確認チェック' in target.locator('#booking-error').inner_text()
        assert not read_bookings(target)
        target.locator('#booking-external-ack').check()
        target.locator('#confirm-booking').click()
        saved = read_bookings(target)
        assert len(saved) == 1
        assert slot(target).get_attribute('class') == 'reserved'
        assert target.evaluate('importedFiles.size') == 0
        assert set(saved[0]) == {'id','name','email','start','end','status','createdAt','cancelledAt'}
        target.reload()
        assert read_bookings(target) == saved
        open_booking(target, 4)
        assert not target.locator('#booking-external-ack').is_checked()
        assert target.locator('#confirm-booking').is_disabled()
    run_booking_test('STEP6 ICSなしの入力・警告・同意前拒否・同意後登録・保存/復元互換', optional_registration)

    def reopen_ack(target, _):
        for action in ['dismiss', 'escape', 'cross']:
            open_booking(target)
            target.locator('#booking-external-ack').check()
            if action == 'escape': target.locator('#reservation-dialog').press('Escape')
            elif action == 'cross': target.locator('.close-button').click()
            else: target.locator('#dismiss-booking').click()
            assert not read_bookings(target)
            open_booking(target)
            assert not target.locator('#booking-external-ack').is_checked()
            assert target.locator('#confirm-booking').is_disabled()
            target.locator('#dismiss-booking').click()
        assert target.locator('#dismiss-booking').inner_text() == '入力をやめる'
    run_booking_test('STEP6 ダイアログ再表示で確認リセット・Esc/×/入力中止のデータ不変', reopen_ack)

    def optional_change(target, _):
        optional_book(target)
        before = read_bookings(target)[0]
        start_change(target)
        assert not target.locator('#reschedule-external-ack').is_checked()
        assert target.locator('#confirm-reschedule').is_disabled()
        assert '外部カレンダー' in target.locator('#reschedule-hint').inner_text()
        target.locator('#reschedule-external-ack').check()
        target.locator('#confirm-reschedule').click()
        after = read_bookings(target)[0]
        assert after == {**before, 'start': before['start']+3600000, 'end':before['end']+3600000}
        assert slot(target, 2).locator('button').count() == 1
        assert slot(target, 4).get_attribute('class') == 'reserved'
        assert_focus(target, '#reservation-list .reschedule-button')
        assert '11:00' in target.locator('#admin-reservation-list').inner_text()
        target.reload()
        assert read_bookings(target)[0] == after
    run_booking_test('STEP6 ICSなしの日時変更・独立した同意・新旧枠・管理者・復元', optional_change)

    def separate_ack(target, _):
        optional_book(target)
        start_change(target)
        target.locator('#reschedule-external-ack').check()
        raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.locator('#reschedule-dialog').press('Escape')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        start_change(target)
        assert not target.locator('#reschedule-external-ack').is_checked()
        assert target.locator('#confirm-reschedule').is_disabled()
        target.locator('#dismiss-reschedule').click()
        open_booking(target, 6)
        assert not target.locator('#booking-external-ack').is_checked()
        assert target.locator('#confirm-booking').is_disabled()
    run_booking_test('STEP6 登録/変更の同意非共有・変更再表示でリセット', separate_ack)

    for prefix in ['booking','reschedule']:
        def state_changes(target, _, prefix=prefix):
            if prefix == 'reschedule':
                optional_book(target)
                start_change(target)
            else: open_booking(target)
            checkbox = target.locator(f'#{prefix}-external-ack')
            confirm = target.locator(f'#confirm-{prefix}')
            checkbox.check()
            assert confirm.is_enabled()
            target.evaluate("""() => {
                window.NativeReader=FileReader;
                window.FileReader=class {readAsText(){window.optionalReader=this;} abort(){this.onabort();}};
                showSelectedFiles([new File(['pending'],'pending.ics')]);
            }""")
            target.wait_for_function('Boolean(window.optionalReader)')
            assert confirm.is_disabled()
            assert not checkbox.is_checked()
            assert '読み込み中' in target.locator(f'#{prefix}-hint').inner_text()
            raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
            # disabledを迂回しても、現在の状態を保存直前に再検証する。
            if prefix == 'booking': target.locator('#booking-form').evaluate('(form) => form.requestSubmit()')
            else: confirm.evaluate('(button) => button.dispatchEvent(new MouseEvent("click"))')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
            target.evaluate("optionalReader.onerror()")
            target.evaluate('async()=>{await importQueue;}')
            assert confirm.is_disabled()
            assert 'エラー' in target.locator(f'#{prefix}-hint').inner_text()
            assert not checkbox.is_checked()
            target.evaluate("""() => {
                window.FileReader=NativeReader;
                document.getElementById('clear-files').click();
            }""")
            assert target.locator(f'#{prefix}-external-warning').is_visible()
            assert not checkbox.is_checked()
            assert confirm.is_disabled()
            checkbox.check()
            assert confirm.is_enabled()
            # 同じ未読み込み状態への再クリアでも、前の同意を使わない。
            target.evaluate("document.getElementById('clear-files').click()")
            assert not checkbox.is_checked()
            assert confirm.is_disabled()
            checkbox.check()
            target.evaluate('source => showSelectedFiles([new File([source], "ok.ics")])', empty_ics)
            target.evaluate('async()=>{await importQueue;}')
            assert target.locator(f'#{prefix}-external-warning').is_hidden()
            assert not checkbox.is_checked()
            assert confirm.is_enabled()
            assert '最新性は保証' in target.locator(f'#{prefix}-hint').inner_text()
            target.evaluate("document.getElementById('clear-files').click()")
            assert target.locator(f'#{prefix}-external-warning').is_visible()
            assert confirm.is_disabled()
        run_booking_test(f'STEP6 {prefix}の読込中/エラー/クリア/成功と同意リセット・確定競合', state_changes)

    for state in ['loading','error','unloaded','invalid']:
        def domain_policy(target, _, state=state):
            optional_book(target)
            raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
            messages = target.evaluate("""state => {
                if(state === 'loading') pendingImports=1;
                if(state === 'error') importFailed=true;
                openReservationDialog(dateAt(0),4);
                const booking = state === 'invalid' ? {context:{}} : bookingContext('booking');
                let first;
                try {Reservations.register({...selectedRange,name:'検証',email:'test@example.com',...booking});first='';}catch(e){first=e.message;}
                document.getElementById('reservation-dialog').close();
                startReschedule(reservations[0].id);openReservationDialog(dateAt(0),4);
                const change = state === 'invalid' ? {context:{}} : bookingContext('reschedule');
                let second;
                try {Reservations.reschedule({snapshot:rescheduleSnapshot,...rescheduleRange,...change});second='';}catch(e){second=e.message;}
                return [first,second];
            }""", state)
            assert all(messages), messages
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
        run_booking_test(f'STEP6 保存処理がICS状態/同意を再検証 {state}', domain_policy)

    for operation in ['register','change']:
        for reason in ['overlap','past']:
            def optional_reject(target, _, operation=operation, reason=reason):
                optional_book(target)
                raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
                message = target.evaluate("""args => {
                    const range=args.reason==='past' ? Calendar.slotRange(new Date(Date.UTC(2026,5,26)),0) : {start:reservations[0].start,end:reservations[0].end};
                    if (args.operation==='change') {
                        const second={...reservations[0],id:'second',...Calendar.slotRange(displayedMonday,6)};
                        BookingStorage.write([...reservations,second]);reloadReservations();
                        startReschedule(second.id);
                        openReservationDialog(dateAt(0),4);
                        rescheduleRange=range;
                        document.getElementById('reschedule-external-ack').checked=true;
                        try {Reservations.reschedule({...range,snapshot:second,...bookingContext('reschedule')});return '';}catch(e){return e.message;}
                    }
                    openReservationDialog(dateAt(0),4);
                    selectedRange=range;
                    document.getElementById('booking-external-ack').checked=true;
                    try {Reservations.register({...range,name:'追加',email:'add@example.com',...bookingContext('booking')});return '';}catch(e){return e.message;}
                }""", {'operation':operation,'reason':reason})
                assert '過去' in message if reason == 'past' else '予約がある' in message
                if operation == 'register':
                    assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
                else:
                    assert read_bookings(target)[0] == json.loads(raw)['reservations'][0]
                    assert read_bookings(target)[1]['start'] == int(datetime(2026,6,29,3,tzinfo=timezone.utc).timestamp()*1000)
            run_booking_test(f'STEP6 ICSなしでも{operation}の{reason}を拒否', optional_reject)

    def partial_error(target, _):
        open_booking(target)
        target.locator('#booking-external-ack').check()
        target.locator('#dismiss-booking').click()
        load_ics(target)
        # 同時にキューへ追加した一部が失敗しても、後続成功でエラーを隠さない。
        target.evaluate("""sources => {
            showSelectedFiles([new File([sources[0]],'good.ics'),new File(['bad'],'bad.ics')]);
            showSelectedFiles([new File([sources[1]],'queued.ics')]);
        }""", [event('partial'), empty_ics])
        target.evaluate('async()=>{await importQueue;}')
        open_booking(target)
        assert 'エラー' in target.locator('#booking-hint').inner_text()
        assert 'bad.ics' in target.locator('#import-error').inner_text()
        assert target.locator('#confirm-booking').is_disabled()
        assert target.locator('#booking-external-warning').is_hidden()
        target.locator('#dismiss-booking').click()
        load_ics(target)
        open_booking(target)
        assert target.locator('#confirm-booking').is_enabled()
        assert target.locator('#booking-external-warning').is_hidden()
    run_booking_test('STEP6 追加/複数ICSの部分失敗・後続成功でエラーを隠さず正常再読込で復帰', partial_error)

    for count in [16,20]:
        def optional_many(target, _, count=count):
            seed(target,count)
            target.locator('#calendar-body tr').nth(17).locator('td').nth(1).locator('button').click()
            target.locator('#customer-name').fill('ICSなし追加')
            target.locator('#customer-email').fill('optional@example.com')
            target.locator('#booking-external-ack').check()
            target.locator('#confirm-booking').click()
            assert len([r for r in read_bookings(target) if r['status']=='confirmed'])==count+1
            if count == 20:
                target.locator('#booking-next').click()
                assert target.locator('#booking-page').inner_text()=='2 / 2ページ'
                assert 'ICSなし追加' in target.locator('#reservation-list').inner_text()
        run_booking_test(f'STEP6 ICSなしで{count+1}件目登録・確定ページ表示', optional_many)

    def cancelled_pages(target, _):
        seed(target,21)
        target.evaluate("""()=>{
            const items=BookingStorage.read().filter(item=>item.status==='confirmed').map(item=>({...item,status:'cancelled',cancelledAt:Date.now()}));
            BookingStorage.write(items);reloadReservations();
        }""")
        target.locator('#cancelled-tab').click()
        assert target.locator('#reservation-list .reservation-card').count()==20
        target.locator('#booking-next').click()
        assert target.locator('#booking-page').inner_text()=='2 / 2ページ'
        assert '全21件中 21〜21件を表示' in target.locator('#booking-range').inner_text()
        assert '利用者20' in target.locator('#reservation-list').inner_text()
        assert target.locator('#reservation-list button').count()==0
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.reload()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        assert len(read_bookings(target))==21
    run_booking_test('STEP6 キャンセル履歴21件のページ・参照専用・再読込保持', cancelled_pages)

    for operation in ['booking','reschedule']:
        def optional_storage_failure(target, _, operation=operation):
            if operation == 'reschedule':
                optional_book(target)
                start_change(target)
            else: open_booking(target)
            raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
            target.locator(f'#{operation}-external-ack').check()
            target.evaluate("() => {Storage.prototype.setItem=()=>{throw Error('quota');};}")
            target.locator(f'#confirm-{operation}').click()
            assert '保存できません' in target.locator(f'#{operation}-error').inner_text()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
            assert not target.locator('#operation-status').inner_text()
        run_booking_test(f'STEP6 ICSなし{operation}の保存失敗で元データ保護', optional_storage_failure)

    def optional_layout(target, _):
        optional_book(target)
        payload='<img src=x onerror=window.optionalXSS=true>'+'A'*45
        target.evaluate("""name=>{reservations[0].name=name;BookingStorage.write(reservations);renderAll();}""",payload)
        for width in [1440,390]:
            target.set_viewport_size({'width':width,'height':1000})
            open_booking(target,6)
            assert target.locator('#booking-external-warning').is_visible()
            target.locator('#booking-external-ack').focus()
            target.locator('#booking-external-ack').press('Space')
            assert target.locator('#confirm-booking').is_enabled()
            assert target.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert target.locator('#reservation-dialog').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
            assert target.locator('#booking-external-warning').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
            if os.environ.get('TEST_ARTIFACT_DIR'):
                target.screenshot(path=str(Path(os.environ['TEST_ARTIFACT_DIR'])/f'step6-booking-{width}.png'))
            target.locator('#reservation-dialog').press('Escape')
            start_change(target)
            assert payload in target.locator('#reschedule-before').inner_text()
            assert target.locator('#reschedule-dialog img').count()==0
            assert target.evaluate('window.optionalXSS===undefined')
            assert target.locator('#reschedule-external-warning').is_visible()
            assert target.locator('#reschedule-dialog').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
            if os.environ.get('TEST_ARTIFACT_DIR'):
                target.screenshot(path=str(Path(os.environ['TEST_ARTIFACT_DIR'])/f'step6-change-{width}.png'))
            target.locator('#reschedule-external-ack').focus()
            target.locator('#reschedule-external-ack').press('Space')
            assert target.locator('#confirm-reschedule').is_enabled()
            target.locator('#reschedule-dialog').press('Escape')
            assert_focus(target,'#reservation-list .reschedule-button')
        assert read_bookings(target)[0]['name']==payload
    run_booking_test('STEP6 未確認チェック/警告の1440px/390px・Space/Esc・フォーカス・XSS', optional_layout)


    # Medium回帰: 呼び出し側の状態/同意ではなく、現在の操作に結び付いたトークンを検証。
    def prepare_context(target, prefix):
        seed(target,1)
        if prefix=='booking': open_booking(target,4)
        else: start_change(target)
        target.locator(f'#{prefix}-external-ack').check()
        target.evaluate("""prefix=>{
            window.heldContext=bookingContext(prefix);
            window.heldOptions={...(prefix==='booking'?selectedRange:rescheduleRange)};
            if(prefix==='reschedule') heldOptions.snapshot={...rescheduleSnapshot};
        }""",prefix)

    def direct_save(target, prefix, fresh=False):
        return target.evaluate("""args=>{
            const options={...heldOptions,name:'直接登録',email:'direct@example.com',
                ...(args.fresh?bookingContext(args.prefix):heldContext),
                // この偽装値は保存判断に使用されてはいけない。
                icsStatus:'ready',externalAcknowledged:true,events:[]};
            try {
                if(args.prefix==='booking') Reservations.register(options);
                else Reservations.reschedule(options);
                return {saved:true,message:''};
            }catch(e){return {saved:false,message:e.message};}
        }""",{'prefix':prefix,'fresh':fresh})

    for prefix in ['booking','reschedule']:
        for transition in ['clear','error','ready-busy','loading','uncheck','recheck','close','reopen','other-operation']:
            def stale_context(target, _, prefix=prefix, transition=transition):
                prepare_context(target,prefix)
                dialog='#reservation-dialog' if prefix=='booking' else '#reschedule-dialog'
                if transition=='clear': target.evaluate("document.getElementById('clear-files').click()")
                elif transition=='error':
                    target.evaluate("showSelectedFiles([new File(['bad'],'bad.ics')])")
                    target.evaluate('async()=>{await importQueue;}')
                elif transition=='ready-busy':
                    target.evaluate('source=>showSelectedFiles([new File([source],"busy.ics")])',event('new-conflict',start='20260629T110000',end='20260629T113000'))
                    target.evaluate('async()=>{await importQueue;}')
                elif transition=='loading':
                    target.evaluate("""()=>{
                        window.NativeReader=FileReader;
                        window.FileReader=class {readAsText(){window.mediumReader=this;}};
                        showSelectedFiles([new File(['pending'],'pending.ics')]);
                    }""")
                    target.wait_for_function('Boolean(window.mediumReader)')
                elif transition in ['uncheck','recheck']:
                    target.locator(f'#{prefix}-external-ack').uncheck()
                    if transition=='recheck': target.locator(f'#{prefix}-external-ack').check()
                elif transition=='close': target.locator(dialog).press('Escape')
                elif transition=='reopen':
                    target.locator(dialog).press('Escape')
                    if prefix=='booking': open_booking(target,4)
                    else: start_change(target)
                    target.locator(f'#{prefix}-external-ack').check()
                else:
                    target.locator(dialog).press('Escape')
                    if prefix=='booking':
                        start_change(target)
                        target.locator('#reschedule-external-ack').check()
                    else:
                        open_booking(target,4)
                        target.locator('#booking-external-ack').check()
                raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
                result=direct_save(target,prefix)
                assert not result['saved'],(prefix,transition,result)
                assert '再確認' in result['message'],result
                assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
                if transition=='ready-busy':
                    # 最新トークンでも古いevents:[]を渡して重複判定を回避できない。
                    fresh=direct_save(target,prefix,fresh=True)
                    assert not fresh['saved'] and 'ICS予定' in fresh['message'],fresh
                    assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
                if transition=='loading':
                    target.evaluate('async()=>{mediumReader.onerror();await importQueue;window.FileReader=NativeReader;}')
            run_booking_test(f'STEP6 Medium 古いcontext拒否・保存不変 {prefix}/{transition}',stale_context)

    for prefix in ['booking','reschedule']:
        for recovery in ['clear','error','loaded-safe']:
            def latest_context(target, _, prefix=prefix, recovery=recovery):
                prepare_context(target,prefix)
                before=read_bookings(target)
                if recovery=='clear':
                    target.evaluate("document.getElementById('clear-files').click()")
                    target.locator(f'#{prefix}-external-ack').check()
                else:
                    if recovery=='error':
                        target.evaluate("showSelectedFiles([new File(['bad'],'bad.ics')])")
                        target.evaluate('async()=>{await importQueue;}')
                    target.evaluate('source=>showSelectedFiles([new File([source],"normal.ics")])',empty_ics)
                    target.evaluate('async()=>{await importQueue;}')
                    assert target.locator(f'#{prefix}-external-warning').is_hidden()
                result=direct_save(target,prefix,fresh=True)
                assert result['saved'],result
                after=read_bookings(target)
                assert after[1]==before[1]  # キャンセル履歴維持。
                if prefix=='booking': assert len(after)==len(before)+1
                else:
                    assert len(after)==len(before)
                    assert after[0]=={**before[0],'start':1782698400000,'end':1782700200000}
                target.reload()
                assert read_bookings(target)==after
            run_booking_test(f'STEP6 Medium 最新contextの直接保存・復元 {prefix}/{recovery}',latest_context)

    for prefix in ['booking','reschedule']:
        def latest_events(target, _, prefix=prefix):
            prepare_context(target,prefix)
            # 未読み込みの古い同意トークンから、読み込み済みの最新トークンへ切替。
            target.evaluate('source=>showSelectedFiles([new File([source],"normal.ics")])',empty_ics)
            target.evaluate('async()=>{await importQueue;}')
            target.evaluate('prefix=>{window.heldContext=bookingContext(prefix);}',prefix)
            # トークン取得後に予定が更新されても、保存時は現在のMapを使用。
            target.evaluate("importedEvents.set('last-second',{start:1782698400000,end:1782700200000,status:'CONFIRMED',summary:'直前の予定'})")
            raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
            result=direct_save(target,prefix)
            assert not result['saved'] and 'ICS予定' in result['message'],result
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP6 Medium 現在のICS予定を直接呼び出しでも再取得 {prefix}',latest_events)

    def forged_context(target, _):
        prepare_context(target,'booking')
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        messages=target.evaluate("""()=>{
            const results=[];
            for(const options of [
                {icsStatus:'ready',externalAcknowledged:true,events:[]},
                {context:{...heldContext.context}},
                {context:{},icsStatus:'unloaded',externalAcknowledged:true}
            ]) {
                try{Reservations.register({...heldOptions,name:'偽装',email:'fake@example.com',...options});results.push('');}
                catch(e){results.push(e.message);}
            }
            try{Reservations.configureContext(()=>({icsStatus:'ready',events:[]}));results.push('');}
            catch(e){results.push(e.message);}
            return results;
        }""")
        assert all(messages),messages
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        # 同じトークンを別の予約枠へ転用しない。
        result=target.evaluate("""()=>{try{
            Reservations.register({...Calendar.slotRange(displayedMonday,6),name:'転用',email:'a@example.com',...heldContext});return '';
        }catch(e){return e.message;}}""")
        assert '再確認' in result
    run_booking_test('STEP6 Medium context偽装・別枠転用・取得元差し替えを拒否',forged_context)

    def consumed_context(target, _):
        prepare_context(target,'booking')
        result=direct_save(target,'booking')
        assert result['saved'],result
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        second=direct_save(target,'booking')
        assert not second['saved'] and '再確認' in second['message']
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP6 Medium 成功した操作トークンを再利用しない',consumed_context)

    def final_storage_change(target, _):
        prepare_context(target,'booking')
        target.evaluate("""()=>{
            window.nativeUUID=crypto.randomUUID;
            crypto.randomUUID=()=>{
                const items=BookingStorage.read();
                BookingStorage.write([...items,{...items[0],id:'concurrent',...Calendar.slotRange(displayedMonday,6)}]);
                return 'new-review-id';
            };
        }""")
        result=direct_save(target,'booking')
        assert not result['saved'] and '保存直前' in result['message'],result
        assert [item['id'] for item in read_bookings(target)]==['step3-0','history','concurrent']
        target.evaluate('()=>{crypto.randomUUID=nativeUUID;}')
    run_booking_test('STEP6 Medium 保存直前の予約データ更新も上書きしない',final_storage_change)


    for prefix in ['booking','reschedule']:
        for transition in ['clear','new-busy']:
            def during_commit(target, _, prefix=prefix, transition=transition):
                prepare_context(target,prefix)
                if transition=='new-busy':
                    target.evaluate('source=>showSelectedFiles([new File([source],"ok.ics")])',empty_ics)
                    target.evaluate('async()=>{await importQueue;}')
                    target.evaluate('prefix=>{heldContext=bookingContext(prefix);}',prefix)
                raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
                target.evaluate("""transition=>{
                    window.nativeRead=BookingStorage.read;
                    let reads=0;
                    BookingStorage.read=()=>{
                        const data=nativeRead();
                        reads+=1;
                        if(reads===2) {
                            if(transition==='clear') document.getElementById('clear-files').click();
                            else importedEvents.set('at-commit',{start:1782698400000,end:1782700200000,status:'CONFIRMED'});
                        }
                        return data;
                    };
                }""",transition)
                result=direct_save(target,prefix)
                assert not result['saved'],result
                assert ('再確認' if transition=='clear' else 'ICS予定') in result['message']
                assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
                target.evaluate('()=>{BookingStorage.read=nativeRead;}')
            run_booking_test(f'STEP6 Medium 保存直前の{transition}を再検証 {prefix}',during_commit)


    # STEP 7: 実ダウンロードのバイト列をCSV標準ライブラリと独立したICSライブラリで検証。
    def export_open(target, format, scope='confirmed', names=False, individual=False):
        if format=='csv': target.locator('#csv-scope').select_option(scope)
        else: target.locator('#ics-include-names').set_checked(names)
        target.locator('#reservation-list .ics-export-button' if individual else '#csv-export' if format=='csv' else '#ics-export-all').first.click()
        assert target.locator('#export-dialog').evaluate('(e)=>e.open')

    def export_bytes(target):
        with target.expect_download() as pending:
            target.locator('#confirm-export').click()
        download=pending.value
        assert download.failure() is None
        data=Path(download.path()).read_bytes()
        target.locator('#export-dialog').wait_for(state='hidden')
        return data,download.suggested_filename

    def csv_rows(data):
        assert data.startswith(b'\xef\xbb\xbf')
        return list(csv.reader(io.StringIO(data.decode('utf-8-sig'),newline='')))

    def parsed_calendar(data):
        assert data.endswith(b'\r\n')
        assert b'\n' not in data.replace(b'\r\n',b'') and b'\r' not in data.replace(b'\r\n',b'')
        for line in data.split(b'\r\n'):
            assert len(line)<=75,(len(line),line)
            line.decode('utf-8','strict')
        calendar=ExternalCalendar.from_ical(data)
        assert str(calendar['VERSION'])=='2.0'
        assert calendar.get('PRODID')
        return [item for item in calendar.walk() if item.name=='VEVENT']

    for scope,count in [('confirmed',41),('cancelled',1),('all',42)]:
        def csv_scope(target, _, scope=scope,count=count):
            raw=seed(target)
            target.locator('#booking-search').fill('山田')
            export_open(target,'csv',scope=scope)
            assert f'対象 {count}件' in target.locator('#export-summary').inner_text()
            assert '氏名・メールアドレス' in target.locator('#export-privacy').inner_text()
            data,filename=export_bytes(target)
            rows=csv_rows(data)
            assert rows[0]==['予約ID','氏名','メールアドレス','予約日','開始時刻','終了時刻','状態','登録日時','キャンセル日時']
            assert len(rows)==count+1
            assert all(len(row)==9 for row in rows)
            expected=read_bookings(target)
            expected=[r for r in expected if scope=='all' or r['status']==scope]
            expected.sort(key=lambda r:(r['start'],r['createdAt']))
            assert [r[0] for r in rows[1:]]==[r['id'] for r in expected]
            assert len({r[0] for r in rows[1:]})==count
            assert filename==f'reservations-{scope}-2026-06-29.csv'
            assert 'ダウンロードを開始' in target.locator('#export-status').inner_text()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
            assert target.locator('#booking-search').input_value()=='山田'
        run_booking_test(f'STEP7 CSV実ファイル・BOM・全対象・検索非依存 {scope}',csv_scope)

    def csv_special(target, _):
        seed(target,1)
        name='日本語, "引用"\n2行目;\\終わり'
        target.evaluate("""name=>{
            const items=BookingStorage.read();items[0].name=name;
            items[1].cancelledAt=Date.parse('2026-06-29T15:00:00Z');BookingStorage.write(items);reloadReservations();
        }""",name)
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        export_open(target,'csv',scope='all')
        data,_=export_bytes(target);rows=csv_rows(data)
        assert rows[1][1]==name
        assert rows[1][3:7]==['2026-06-29','09:00','09:30','確定']
        assert rows[1][7]=='1970-01-01 09:00:00' and rows[1][8]==''
        assert rows[2][3]=='2026-06-29' and rows[2][6]=='キャンセル済み'
        assert rows[2][8]=='2026-06-30 00:00:00'
        assert data.endswith(b'\r\n') and b'""' in data
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP7 CSVのJST・元予約日・カンマ/引用符/改行のRFCエスケープ',csv_special)

    for payload in ['=1+1','+SUM(1,2)','-1+2','@SUM(1,2)','  =1+1','\t=1+1','\r=1+1','\n=1+1','\u200b=1+1']:
        def csv_formula(target, _, payload=payload):
            seed(target,1)
            target.evaluate("""id=>{const items=BookingStorage.read();items[0].id=id;items[0].name='=1+1';items[0].email='=test@example.com';BookingStorage.write(items);reloadReservations();}""",payload)
            raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
            export_open(target,'csv')
            data,_=export_bytes(target);row=csv_rows(data)[1]
            assert row[0]=="'"+payload
            assert row[1]=="'=1+1" and row[2]=="'=test@example.com"
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP7 CSVインジェクション対策 {payload!r}',csv_formula)

    for names in [False,True]:
        def ics_bulk(target, _, names=names):
            raw=seed(target,41)
            export_open(target,'ics',names=names)
            assert '対象 41件' in target.locator('#export-summary').inner_text()
            data,filename=export_bytes(target)
            events=parsed_calendar(data)
            expected=[r for r in read_bookings(target) if r['status']=='confirmed']
            assert len(events)==41
            assert len({str(e['UID']) for e in events})==41
            for e,r in zip(events,expected):
                assert e.decoded('DTSTART')==datetime.fromtimestamp(r['start']/1000,timezone.utc)
                assert e.decoded('DTEND')==datetime.fromtimestamp(r['end']/1000,timezone.utc)
                assert e.decoded('DTSTAMP')==datetime(2026,6,29,tzinfo=timezone.utc)
                assert str(e['STATUS'])=='CONFIRMED'
                assert str(e['SUMMARY'])==('予約: '+r['name'] if names else '予約あり')
                uid=hashlib.sha256(('reservation-ledger:v1:'+r['id']).encode()).hexdigest()+'@reservation-ledger.invalid'
                assert str(e['UID'])==uid
                assert r['email'].encode() not in data
            assert filename=='reservations-2026-06-29.ics'
            # アプリ側パーサーとも照合。ただし独立したicalendarが一次検証。
            parsed=target.evaluate('source=>ICSParser.parse(source)',data.decode())
            assert len(parsed)==41 and parsed[0]['start']==expected[0]['start']
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP7 ICS一括実ファイル・外部解析・UTC・プライバシー names={names}',ics_bulk)

    def individual_ics(target, _):
        seed(target,21)
        assert not target.locator('#ics-include-names').is_checked()
        target.locator('#booking-next').click()
        target.locator('#reservation-list .ics-export-button').click()
        assert '対象 1件' in target.locator('#export-summary').inner_text()
        data,filename=export_bytes(target);events=parsed_calendar(data)
        target_item=read_bookings(target)[20]
        assert len(events)==1
        assert events[0].decoded('DTSTART')==datetime.fromtimestamp(target_item['start']/1000,timezone.utc)
        assert str(events[0]['SUMMARY'])=='予約あり'
        assert target_item['name'].encode() not in data and target_item['email'].encode() not in data
        assert filename=='reservation-2026-06-29.ics'
        target.locator('#cancelled-tab').click()
        assert target.locator('#reservation-list .ics-export-button').count()==0
    run_booking_test('STEP7 2ページ目のICS個別出力・初期匿名設定・履歴ボタンなし',individual_ics)

    def ics_text(target, _):
        seed(target,1)
        name='日本語🙂,;\\\r\nBEGIN:VEVENT\n'+'長い名前'*15
        target.evaluate('name=>{const items=BookingStorage.read();items[0].name=name;BookingStorage.write(items);reloadReservations();}',name)
        export_open(target,'ics',names=True)
        data,_=export_bytes(target);events=parsed_calendar(data)
        assert len(events)==1
        assert str(events[0]['SUMMARY'])=='予約: '+name.replace('\r\n','\n')
        assert b'\r\n ' in data
        unfolded=re.sub(r'\r\n[ \t]','',data.decode())
        assert '\\,' in unfolded and '\\;' in unfolded and '\\\\' in unfolded and '\\n' in unfolded
        assert data.decode().count('BEGIN:VEVENT')==2  # 本物1件＋SUMMARY内のエスケープ済み文字列
        assert events[0].decoded('DTSTART').utcoffset()==timedelta(0)
    run_booking_test('STEP7 ICSの日本語/絵文字・TEXTエスケープ・CRLF・75オクテット折返し',ics_text)

    def stable_change_cancel(target, _):
        optional_book(target)
        export_open(target,'ics',individual=True)
        first,_=export_bytes(target);before=parsed_calendar(first)[0]
        export_open(target,'ics',individual=True)
        again,_=export_bytes(target)
        assert str(parsed_calendar(again)[0]['UID'])==str(before['UID'])
        start_change(target)
        target.locator('#reschedule-external-ack').check()
        target.locator('#confirm-reschedule').click()
        export_open(target,'ics',individual=True)
        changed,_=export_bytes(target);after=parsed_calendar(changed)[0]
        assert str(after['UID'])==str(before['UID'])
        assert after.decoded('DTSTART')-before.decoded('DTSTART')==timedelta(hours=1)
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.locator('#confirm-cancel').click()
        export_open(target,'ics')
        assert '対象 0件' in target.locator('#export-summary').inner_text()
        assert target.locator('#confirm-export').is_disabled()
        assert '自動削除されません' in target.locator('#export-dialog').inner_text()
        target.locator('#dismiss-export').click()
        assert read_bookings(target)[0]['status']=='cancelled'
    run_booking_test('STEP7 同一予約の再出力/日時変更のUID安定・キャンセル後の除外',stable_change_cancel)

    def ics_private_id(target, _):
        seed(target,1)
        target.evaluate("""()=>{const items=BookingStorage.read();items[0].id='private@example.com';BookingStorage.write(items);reloadReservations();}""")
        export_open(target,'ics')
        data,_=export_bytes(target)
        assert b'private@example.com' not in data
        assert b'Hanako@Example.COM' not in data
        assert str(parsed_calendar(data)[0]['SUMMARY'])=='予約あり'
    run_booking_test('STEP7 ICS UIDにID内のメール等を平文で含めない',ics_private_id)

    for format in ['csv','ics']:
        def zero_export(target, _, format=format):
            raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
            export_open(target,format)
            assert target.locator('#confirm-export').is_disabled()
            assert '0件' in target.locator('#export-zero').inner_text()
            target.locator('#export-dialog').press('Escape')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP7 {format}0件は案内してファイルを生成しない',zero_export)

    for format in ['csv','ics']:
        for failure in ['corrupt','version','denied']:
            def bad_export_data(target, _, format=format,failure=failure):
                seed(target,1)
                if failure=='denied': target.evaluate("() => {Storage.prototype.getItem=()=>{throw Error('denied');};}")
                else: target.evaluate('raw=>localStorage.setItem(BookingStorage.key,raw)','invalid' if failure=='corrupt' else '{"version":2,"reservations":[]}')
                target.locator('#csv-export' if format=='csv' else '#ics-export-all').click()
                assert '出力できません' in target.locator('#export-status').inner_text()
                assert not target.locator('#export-dialog').evaluate('(e)=>e.open')
                if failure!='denied':
                    assert target.evaluate('localStorage.getItem(BookingStorage.key)')==('invalid' if failure=='corrupt' else '{"version":2,"reservations":[]}')
            run_booking_test(f'STEP7 古い画面データで{format}出力しない {failure}',bad_export_data)

    for format in ['csv','ics']:
        def fresh_export(target, _, format=format):
            seed(target,1)
            export_open(target,format)
            target.evaluate("""()=>{
                const items=BookingStorage.read();items.push({...items[0],id:'new',name:'最新予約',...Calendar.slotRange(displayedMonday,4)});BookingStorage.write(items);
                window.createdURLs=0;window.nativeURL=URL.createObjectURL;URL.createObjectURL=(blob)=>{createdURLs++;return nativeURL(blob);};
            }""")
            raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
            target.locator('#confirm-export').click()
            target.wait_for_function('document.getElementById("export-error").textContent.includes("保存データが変わりました")')
            assert target.evaluate('createdURLs')==0
            assert '対象 2件' in target.locator('#export-summary').inner_text()
            data,_=export_bytes(target)
            assert len(csv_rows(data))-1==2 if format=='csv' else len(parsed_calendar(data))==2
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP7 {format}実行直前に最新データ再取得・件数変更なら再確認',fresh_export)

    def digest_race(target, _):
        seed(target,1)
        export_open(target,'ics')
        target.evaluate("""()=>{
            window.nativeDigest=crypto.subtle.digest.bind(crypto.subtle);
            crypto.subtle.digest=(...args)=>new Promise(resolve=>{window.completeDigest=async()=>resolve(await nativeDigest(...args));});
            window.createdURLs=0;window.nativeURL=URL.createObjectURL;URL.createObjectURL=blob=>{createdURLs++;return nativeURL(blob);};
        }""")
        target.locator('#confirm-export').click()
        target.wait_for_function('Boolean(window.completeDigest)')
        target.evaluate("""async()=>{
            const items=BookingStorage.read();Object.assign(items[0],Calendar.slotRange(displayedMonday,8));BookingStorage.write(items);
            crypto.subtle.digest=nativeDigest;await completeDigest();
        }""")
        target.wait_for_function('document.getElementById("export-error").textContent.includes("生成中")')
        assert target.evaluate('createdURLs')==0
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        data,_=export_bytes(target)
        assert parsed_calendar(data)[0].decoded('DTSTART')==datetime(2026,6,29,4,tzinfo=timezone.utc)
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP7 ICS非同期生成中の予約変更で古い内容をダウンロードしない',digest_race)

    def download_error(target, _):
        seed(target,1)
        export_open(target,'csv')
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.evaluate("() => {window.nativeURL=URL.createObjectURL;URL.createObjectURL=()=>{throw Error('download failed');};}")
        target.locator('#confirm-export').click()
        target.wait_for_function('document.getElementById("export-error").textContent.includes("download failed")')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        assert target.locator('#confirm-export').is_enabled()
        target.evaluate('()=>{URL.createObjectURL=nativeURL;}')
        data,_=export_bytes(target)
        assert len(csv_rows(data))==2
    run_booking_test('STEP7 ダウンロード生成失敗の案内・保存保護・再試行',download_error)

    def object_url_release(target, _):
        seed(target,1)
        target.evaluate("""()=>{
            window.nativeRevoke=URL.revokeObjectURL;window.revokedURLs=[];
            URL.revokeObjectURL=url=>{revokedURLs.push(url);nativeRevoke(url);};
        }""")
        export_open(target,'csv');export_bytes(target)
        assert target.evaluate('revokedURLs.length')==0
        target.clock.run_for(60000)
        assert target.evaluate('revokedURLs.length')==1
        export_open(target,'ics');export_bytes(target)
        target.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
        assert target.evaluate('revokedURLs.length')==2
    run_booking_test('STEP7 Object URLをダウンロード猶予後・ページ離脱時に解放',object_url_release)

    def export_layout_keyboard(target, _):
        raw=seed(target,1)
        payload='<img src=x onerror=window.exportXSS=true>'+'A'*50
        target.evaluate('name=>{const items=BookingStorage.read();items[0].name=name;BookingStorage.write(items);reloadReservations();}',payload)
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        for width in [1440,390]:
            target.set_viewport_size({'width':width,'height':1000})
            target.locator('#csv-export').press('Enter')
            assert target.locator('#export-dialog').evaluate('(e)=>e.open')
            assert '対象 1件' in target.locator('#export-summary').inner_text()
            assert target.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert target.locator('#export-dialog').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
            if os.environ.get('TEST_ARTIFACT_DIR'):
                target.screenshot(path=str(Path(os.environ['TEST_ARTIFACT_DIR'])/f'step7-export-{width}.png'))
            target.locator('#export-dialog').press('Escape')
            assert_focus(target,'#csv-export')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
            target.locator('#ics-include-names').focus();target.locator('#ics-include-names').press('Space')
            export_open(target,'ics',names=True)
            data,_=export_bytes(target)
            assert str(parsed_calendar(data)[0]['SUMMARY'])=='予約: '+payload
            assert target.locator('#export-dialog img').count()==0
            assert target.evaluate('window.exportXSS===undefined')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP7 1440px/390px・キーボード/Esc/フォーカス・XSS・保存不変',export_layout_keyboard)

    for format in ['csv','ics']:
        def export_confirm_error(target, _, format=format):
            seed(target,1)
            export_open(target,format)
            target.evaluate("""() => {
                window.exportURLs=0;
                URL.createObjectURL=()=>{window.exportURLs++;throw new Error('unexpected download')};
                localStorage.setItem(BookingStorage.key,'corrupt after preview');
            }""")
            target.locator('#confirm-export').click()
            target.wait_for_function("document.getElementById('export-error').textContent.includes('出力できません')")
            assert target.evaluate('window.exportURLs')==0
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')=='corrupt after preview'
        run_booking_test(f'STEP7 {format}確認後の保存データ異常でも出力停止',export_confirm_error)

    def export_cancelled_individual(target, _):
        seed(target,1)
        export_open(target,'ics',individual=True)
        target.evaluate("""() => {
            const items=BookingStorage.read();
            items[0].status='cancelled';items[0].cancelledAt=Date.now();
            BookingStorage.write(items);
            window.exportURLs=0;URL.createObjectURL=()=>{window.exportURLs++;throw new Error('unexpected download')};
        }""")
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.locator('#confirm-export').click()
        assert '0件' in target.locator('#export-zero').inner_text()
        assert target.locator('#confirm-export').is_disabled()
        assert target.evaluate('window.exportURLs')==0
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP7 個別ICS確認後のキャンセルは最新状態で出力除外',export_cancelled_individual)


    # STEP 8: 実ダウンロード・厳密な全件検証・置き換え・保存不変と競合。
    def backup_document(items):
        return {'format':'reservation-ledger.backup','backupVersion':1,'exportedAt':'2026-06-29T00:00:00.000Z',
                'reservationCount':len(items),'data':{'version':1,'reservations':items}}

    def admin_backup(target):
        target.evaluate("location.hash='admin'")
        target.locator('#admin-view').wait_for(state='visible')

    def restore_file(target, document, wait=True, name='backup.json'):
        admin_backup(target)
        if not target.locator('#restore-dialog').evaluate('(e)=>e.open'):
            target.locator('#open-restore').click()
        source=document if isinstance(document,str) else json.dumps(document,ensure_ascii=False)
        target.locator('#restore-file').set_input_files({'name':name,'mimeType':'application/json','buffer':source.encode('utf-8')})
        if wait:
            target.wait_for_function("document.getElementById('restore-count').textContent.includes('検証済み') || Boolean(document.getElementById('restore-error').textContent)")

    def write_count(target):
        target.evaluate("""()=>{window.realSetItem=Storage.prototype.setItem;window.backupWrites=0;
          Storage.prototype.setItem=function(key,value){if(key===BookingStorage.key)window.backupWrites++;return realSetItem.call(this,key,value)};}""")

    for count in [0,41]:
        def backup_download(target, _, count=count):
            if count: seed(target,count)
            original=read_bookings(target);raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
            load_ics(target)
            admin_backup(target)
            target.locator('#admin-search').fill('存在しない')
            target.locator('#save-backup').click()
            assert f'全予約 {len(original)}件' in target.locator('#backup-count').inner_text()
            assert '個人情報' in target.locator('#backup-privacy').inner_text()
            target.evaluate("()=>{window.nativeObjectURL=URL.createObjectURL;URL.createObjectURL=blob=>{window.backupMime=blob.type;return nativeObjectURL(blob)}}")
            with target.expect_download() as pending: target.locator('#confirm-backup').click()
            dl=pending.value;assert dl.failure() is None
            data=Path(dl.path()).read_bytes();doc=json.loads(data.decode('utf-8'))
            assert doc==backup_document(original)
            assert set(doc)=={'format','backupVersion','exportedAt','reservationCount','data'}
            assert doc['data']['reservations']==original
            assert target.evaluate('backupMime')=='application/json;charset=utf-8'
            assert dl.suggested_filename=='reservation-backup-2026-06-29.json'
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
            assert_focus(target,'#save-backup')
            assert target.locator('#admin-search').input_value()=='存在しない'
        run_booking_test(f'STEP8 JSON実ファイル・全予約/日本語/形式/日時/件数・保存不変 {count}件',backup_download)

    def restore_empty(target, _):
        seed(target,3);items=read_bookings(target)
        # 過去の確定予約も、通常登録の過去日時チェックとは切り離して保持する。
        items[0]['start']-=7*86400000;items[0]['end']-=7*86400000
        target.evaluate('localStorage.removeItem(BookingStorage.key);reloadReservations()')
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        restore_file(target,backup_document(items))
        assert '0件' in target.locator('#restore-current').inner_text()
        assert target.locator('#restore-replace-warning').is_hidden()
        assert target.locator('#confirm-restore').is_enabled()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        write_count(target);target.locator('#confirm-restore').click()
        assert target.evaluate('backupWrites')==1
        assert read_bookings(target)==items
        stored=target.evaluate('JSON.parse(localStorage.getItem(BookingStorage.key))')
        assert set(stored)=={'version','reservations'} and stored['version']==1
        assert '復元しました' in target.locator('#backup-status').inner_text()
        assert_focus(target,'#open-restore')
        assert '全4件' in target.locator('#admin-range').inner_text()
        assert target.locator('#calendar-body td.reserved').count()==2
        target.reload();assert read_bookings(target)==items
        assert target.locator('#admin-reservation-list .reservation-card').count()==4
        assert target.evaluate('icsStatus()')=='unloaded'
        target.evaluate("location.hash='booking'");target.locator('#booking-view').wait_for(state='visible')
        open_booking(target,6)
        assert target.locator('#confirm-booking').is_disabled()
        target.locator('#booking-external-ack').check();target.locator('#confirm-booking').click()
        assert len(read_bookings(target))==5
    run_booking_test('STEP8 空へ復元・過去/履歴・setItem1回・一覧/暦/再読込・ICS任意同意',restore_empty)

    def replace_confirm(target, _):
        seed(target,1);replacement=read_bookings(target)
        replacement[0]['id']='replacement';replacement[0]['name']='置き換え済み'
        seed(target,41)
        admin_backup(target);target.locator('#admin-next').click();target.locator('#admin-next').click()
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        restore_file(target,backup_document(replacement))
        assert '42件' in target.locator('#restore-current').inner_text()
        assert '2件' in target.locator('#restore-count').inner_text()
        assert 'すべて置き換え' in target.locator('#restore-replace-warning').inner_text()
        assert target.locator('#confirm-restore').is_disabled()
        target.locator('#confirm-restore').dispatch_event('click')
        assert '確認チェック' in target.locator('#restore-error').inner_text()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        target.locator('#restore-replace-ack').check();write_count(target)
        target.locator('#confirm-restore').click()
        assert target.evaluate('backupWrites')==1 and read_bookings(target)==replacement
        assert target.locator('#admin-page').inner_text()=='1 / 1ページ'
        assert '置き換え済み' in target.locator('#admin-reservation-list').inner_text()
    run_booking_test('STEP8 既存42件・専用確認なし拒否・全置換・ページ補正',replace_confirm)

    for action in ['escape','dismiss','reopen']:
        def restore_cancel(target, _, action=action):
            raw=seed(target,1);doc=backup_document(read_bookings(target))
            restore_file(target,doc);target.locator('#restore-replace-ack').check()
            target.evaluate("()=>{window.noDownload=0;URL.createObjectURL=()=>{window.noDownload++;throw Error('unexpected')}}")
            if action=='escape':target.locator('#restore-dialog').press('Escape')
            else:target.locator('#dismiss-restore').click()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
            assert target.evaluate('noDownload')==0
            assert_focus(target,'#open-restore')
            if action=='reopen':
                restore_file(target,doc)
                assert not target.locator('#restore-replace-ack').is_checked()
                assert target.locator('#confirm-restore').is_disabled()
        run_booking_test(f'STEP8 復元中止/確認リセット・保存不変 {action}',restore_cancel)

    invalid_cases=['json','format','backupVersion','storageVersion','array','count','exportedAt','outerExtra','itemExtra',
                   'duplicateID','duplicateSlot','startType','range','weekday','status','cancelledAt','confirmedCancel','createdAt','name','email','nullItem']
    for case in invalid_cases:
        def invalid_backup(target, _, case=case):
            raw=seed(target,3);doc=backup_document(read_bookings(target));items=doc['data']['reservations'];one=items[0]
            if case=='json':doc='{invalid'
            elif case=='format':doc['format']='other'
            elif case=='backupVersion':doc['backupVersion']=2
            elif case=='storageVersion':doc['data']['version']=2
            elif case=='array':doc['data']['reservations']={}
            elif case=='count':doc['reservationCount']+=1
            elif case=='exportedAt':doc['exportedAt']='not-a-date'
            elif case=='outerExtra':doc['ics']='must not restore'
            elif case=='itemExtra':one['unexpected']='secret'
            elif case=='duplicateID':items[1]['id']=one['id']
            elif case=='duplicateSlot':items[1]['start']=one['start'];items[1]['end']=one['end']
            elif case=='startType':one['start']=str(one['start'])
            elif case=='range':one['end']+=60000
            elif case=='weekday':one['start']-=86400000;one['end']-=86400000
            elif case=='status':one['status']='invalid'
            elif case=='cancelledAt':items[-1]['cancelledAt']=None
            elif case=='confirmedCancel':one['cancelledAt']=one['start']
            elif case=='createdAt':one['createdAt']=one['start']+1
            elif case=='name':one['name']=' '
            elif case=='email':one['email']='not-an-email'
            elif case=='nullItem':items[1]=None
            restore_file(target,doc)
            assert target.locator('#restore-error').inner_text()
            assert target.locator('#confirm-restore').is_disabled()
            target.locator('#confirm-restore').dispatch_event('click')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP8 不正1件でも全体拒否・保存不変 {case}',invalid_backup)

    def restore_failure(target, _):
        raw=seed(target,1);doc=backup_document(read_bookings(target));doc['data']['reservations'][0]['name']='新しい名前'
        restore_file(target,doc);target.locator('#restore-replace-ack').check()
        target.evaluate("()=>{window.originalSet=Storage.prototype.setItem;Storage.prototype.setItem=()=>{throw Error('quota')}}")
        target.locator('#confirm-restore').click()
        assert '保存できません' in target.locator('#restore-error').inner_text()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        assert '復元しました' not in target.locator('#backup-status').inner_text()
        target.evaluate('()=>{Storage.prototype.setItem=originalSet}')
        target.locator('#confirm-restore').click()
        assert read_bookings(target)[0]['name']=='新しい名前'
    run_booking_test('STEP8 保存失敗は元データ保持・成功表示なし・再試行',restore_failure)

    for action in ['add','change','cancel']:
        def restore_other_tab(target, isolated, action=action):
            seed(target,1);restore_file(target,backup_document(read_bookings(target)));target.locator('#restore-replace-ack').check()
            other=isolated.new_page();other.goto(url)
            other.evaluate("""action=>{const items=BookingStorage.read();
              if(action==='add')items.push({...items[0],id:'another',...Calendar.slotRange(displayedMonday,6)});
              if(action==='change')items[0].name='別タブ変更';
              if(action==='cancel'){items[0].status='cancelled';items[0].cancelledAt=Date.now();}
              BookingStorage.write(items);} """,action)
            target.wait_for_function("document.getElementById('restore-error').textContent.includes('別タブ')")
            raw=other.evaluate('localStorage.getItem(BookingStorage.key)')
            assert target.locator('#confirm-restore').is_disabled()
            assert not target.locator('#restore-replace-ack').is_checked()
            target.locator('#confirm-restore').dispatch_event('click')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP8 復元確認中の実別タブ{action}で停止',restore_other_tab)

    def restore_immediate_change(target, _):
        seed(target,1);doc=backup_document(read_bookings(target))
        target.evaluate('localStorage.removeItem(BookingStorage.key)')
        restore_file(target,doc)
        # storageイベントが自分のタブに来なくても、直前の実データ照合で拒否。
        target.evaluate('doc=>BookingStorage.write(doc.data.reservations)',doc)
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.locator('#confirm-restore').click()
        assert '保存データが変わりました' in target.locator('#restore-error').inner_text()
        assert target.locator('#confirm-restore').is_disabled()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP8 空確認後の直前登録も再取得して上書き拒否',restore_immediate_change)

    for action in ['load','error']:
        def delayed_backup_file(target, _, action=action):
            raw=seed(target,1);doc=backup_document(read_bookings(target));admin_backup(target);target.locator('#open-restore').click()
            target.evaluate("""()=>{window.jsonReaders=[];window.aborts=0;window.NativeReader=FileReader;
              window.FileReader=class{constructor(){jsonReaders.push(this);this.readyState=0}readAsArrayBuffer(){this.readyState=1}abort(){this.readyState=2;aborts++}};}""")
            restore_file(target,doc,wait=False,name='old.json');restore_file(target,doc,wait=False,name='new.json')
            assert target.evaluate('aborts')==1
            target.evaluate("""doc=>{jsonReaders[1].result=new TextEncoder().encode(JSON.stringify(doc)).buffer;jsonReaders[1].readyState=2;jsonReaders[1].onload()}""",doc)
            assert '検証済み' in target.locator('#restore-count').inner_text()
            target.evaluate("""action=>{jsonReaders[0].result='{bad';jsonReaders[0].readyState=2;if(action==='load')jsonReaders[0].onload();else jsonReaders[0].onerror()}""",action)
            assert not target.locator('#restore-error').inner_text()
            target.locator('#dismiss-restore').click()
            target.evaluate("()=>{jsonReaders[1].onload();FileReader=NativeReader}")
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP8 読込中止・再選択・旧世代遅延{action}無視',delayed_backup_file)

    def backup_changed(target, _):
        seed(target,1);admin_backup(target);target.locator('#save-backup').click()
        target.evaluate("()=>{const items=BookingStorage.read();items[0].name='変更後';BookingStorage.write(items);window.backupURLs=0;URL.createObjectURL=()=>{backupURLs++;throw Error('unexpected')}}")
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.locator('#confirm-backup').click()
        assert '保存データが変わりました' in target.locator('#backup-error').inner_text()
        assert target.evaluate('backupURLs')==0
        target.locator('#backup-dialog').press('Escape')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        assert_focus(target,'#save-backup')
    run_booking_test('STEP8 保存確認後の変更は再確認・中止でファイルなし',backup_changed)

    def restored_exports(target, _):
        seed(target,21);doc=backup_document(read_bookings(target));load_ics(target)
        target.evaluate('localStorage.removeItem(BookingStorage.key)')
        restore_file(target,doc);target.locator('#confirm-restore').click()
        assert target.evaluate('icsStatus()')=='ready' # 現在のICSは保持。ファイルにはICSなし。
        target.evaluate("location.hash='booking'");target.locator('#booking-view').wait_for(state='visible')
        target.locator('#booking-next').click();assert target.locator('#reservation-list .reservation-card').count()==1
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        export_open(target,'csv',scope='all');data,_=export_bytes(target);assert len(csv_rows(data))==23
        export_open(target,'ics');data,_=export_bytes(target);assert len(parsed_calendar(data))==21
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP8 復元後21件ページ・CSV/ICS全件・現在ICS保持',restored_exports)

    def restore_layout(target, _):
        seed(target,1);items=read_bookings(target);items[0]['name']='<img src=x onerror=window.backupXSS=true>'+'長'*50
        doc=backup_document(items);raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        for width in [1440,390]:
            target.set_viewport_size({'width':width,'height':900})
            restore_file(target,doc,name='<img src=x onerror=window.backupXSS=true>.json')
            assert target.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert target.locator('#restore-dialog').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
            target.locator('#restore-replace-ack').focus();target.locator('#restore-replace-ack').press('Space')
            assert target.locator('#confirm-restore').is_enabled()
            if os.environ.get('TEST_ARTIFACT_DIR'):target.screenshot(path=str(Path(os.environ['TEST_ARTIFACT_DIR'])/f'step8-restore-{width}.png'))
            target.locator('#restore-dialog').press('Escape');assert_focus(target,'#open-restore')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        restore_file(target,doc);target.locator('#restore-replace-ack').check();target.locator('#confirm-restore').press('Enter')
        assert '<img' in target.locator('#admin-reservation-list').inner_text()
        assert target.locator('#admin-reservation-list img').count()==0
        assert target.evaluate('window.backupXSS===undefined')
        assert_focus(target,'#open-restore')
    run_booking_test('STEP8 1440/390・長文/XSS・Space/Enter/Esc・フォーカス',restore_layout)


    for stage in ['backup-open','backup-confirm','restore-open','restore-confirm']:
        def backup_read_failure(target, _, stage=stage):
            raw=seed(target,1);doc=backup_document(read_bookings(target));admin_backup(target)
            if stage=='backup-confirm':target.locator('#save-backup').click()
            if stage=='restore-confirm':restore_file(target,doc);target.locator('#restore-replace-ack').check()
            target.evaluate("()=>{window.oldRead=Storage.prototype.getItem;Storage.prototype.getItem=()=>{throw Error('denied')}}")
            target.locator({'backup-open':'#save-backup','backup-confirm':'#confirm-backup','restore-open':'#open-restore','restore-confirm':'#confirm-restore'}[stage]).click()
            selector='#backup-status' if stage.endswith('open') else '#backup-error' if stage.startswith('backup') else '#restore-error'
            assert 'アクセスできません' in target.locator(selector).inner_text()
            target.evaluate('()=>{Storage.prototype.getItem=oldRead}')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP8 保存領域の読取拒否で停止・元データ保護 {stage}',backup_read_failure)

    for existing in [False,True]:
        def restore_zero(target, _, existing=existing):
            if existing:seed(target,1)
            restore_file(target,backup_document([]))
            if existing:
                assert target.locator('#confirm-restore').is_disabled();target.locator('#restore-replace-ack').check()
            write_count(target);target.locator('#confirm-restore').click()
            assert read_bookings(target)==[] and target.evaluate('backupWrites')==1
            assert target.locator('#admin-reservation-list .reservation-card').count()==0
            assert '0件' in target.locator('#backup-status').inner_text()
        run_booking_test(f'STEP8 0件の復元・既存ありなら明示確認 existing={existing}',restore_zero)

    def invalid_utf8(target, _):
        raw=seed(target,1);doc=backup_document(read_bookings(target));source=json.dumps(doc,ensure_ascii=False).encode().replace('山田'.encode(),b'\xff',1)
        admin_backup(target);target.locator('#open-restore').click()
        target.locator('#restore-file').set_input_files({'name':'broken.json','mimeType':'application/json','buffer':source})
        target.wait_for_function("document.getElementById('restore-error').textContent.includes('UTF-8')")
        assert target.locator('#confirm-restore').is_disabled()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        # UTF-8 BOM付きの正常ファイルは受け付ける。
        restore_file(target,'\ufeff'+json.dumps(doc,ensure_ascii=False))
        assert '検証済み' in target.locator('#restore-count').inner_text()
    run_booking_test('STEP8 不正UTF-8は文字置換せず拒否・正常BOMを受理',invalid_utf8)

    def file_error_retry(target, _):
        raw=seed(target,1);doc=backup_document(read_bookings(target));admin_backup(target);target.locator('#open-restore').click()
        target.evaluate("()=>{window.actualReader=FileReader;window.FileReader=class{readAsArrayBuffer(){this.onerror()}}}")
        restore_file(target,doc)
        assert '読み込めません' in target.locator('#restore-error').inner_text()
        assert target.locator('#restore-file').input_value()==''
        target.evaluate('()=>{FileReader=actualReader}')
        restore_file(target,doc)
        assert '検証済み' in target.locator('#restore-count').inner_text()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP8 FileReader失敗・同じファイル再選択で復帰',file_error_retry)

    def pending_close(target, _):
        raw=seed(target,1);doc=backup_document(read_bookings(target));admin_backup(target);target.locator('#open-restore').click()
        target.evaluate("""()=>{window.actualReader=FileReader;window.fileAbortCount=0;window.FileReader=class{
          readAsArrayBuffer(){window.waitingJSON=this;this.readyState=1}abort(){this.readyState=2;fileAbortCount++}}}""")
        restore_file(target,doc,wait=False)
        target.locator('#restore-dialog').press('Escape')
        assert target.evaluate('fileAbortCount')==1
        target.evaluate("doc=>{waitingJSON.result=new TextEncoder().encode(JSON.stringify(doc)).buffer;waitingJSON.onload();FileReader=actualReader}",doc)
        assert not target.locator('#restore-dialog').evaluate('(e)=>e.open')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        restore_file(target,doc)
        assert target.locator('#confirm-restore').is_disabled()
    run_booking_test('STEP8 読み込み途中のEsc・abort・遅延完了後も保存なし',pending_close)

    def backup_resources(target, _):
        raw=seed(target,1);admin_backup(target)
        target.evaluate("""()=>{window.normalURL=URL.createObjectURL;window.normalRevoke=URL.revokeObjectURL;window.backupRevoked=[];
          URL.createObjectURL=()=>{throw Error('blob failed')};URL.revokeObjectURL=url=>{backupRevoked.push(url);normalRevoke(url)}}""")
        target.locator('#save-backup').click();target.locator('#confirm-backup').click()
        assert 'blob failed' in target.locator('#backup-error').inner_text()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        target.evaluate('()=>{URL.createObjectURL=normalURL}')
        with target.expect_download() as pending:target.locator('#confirm-backup').click()
        assert pending.value.failure() is None
        assert target.evaluate('backupRevoked.length')==0
        target.clock.run_for(60000);assert target.evaluate('backupRevoked.length')==1
        target.locator('#save-backup').click()
        with target.expect_download() as pending:target.locator('#confirm-backup').click()
        assert pending.value.failure() is None
        target.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
        assert target.evaluate('backupRevoked.length')==2
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP8 Blob失敗時保護・再試行・URLを時間/離脱で解放',backup_resources)

    def restore_ics_conflict(target, _):
        seed(target,1);doc=backup_document(read_bookings(target));target.evaluate('localStorage.removeItem(BookingStorage.key);reloadReservations()')
        load_ics(target,event('restore-conflict',start='20260629T090000',end='20260629T093000'))
        restore_file(target,doc);target.locator('#confirm-restore').click()
        assert read_bookings(target)==doc['data']['reservations']
        assert '競合' in target.locator('#conflict-warning').inner_text()
        assert target.evaluate('importedEvents.size')==1
    run_booking_test('STEP8 現在ICSとの競合は履歴復元を妨げず既存警告へ反映',restore_ics_conflict)

    def reselect_after_conflict(target, isolated):
        seed(target,1);doc=backup_document(read_bookings(target));restore_file(target,doc);target.locator('#restore-replace-ack').check()
        other=isolated.new_page();other.goto(url);other.evaluate("()=>{const items=BookingStorage.read();items[0].name='最新';BookingStorage.write(items)}")
        target.wait_for_function("document.getElementById('restore-error').textContent.includes('別タブ')")
        assert target.locator('#restore-file').input_value()==''
        restore_file(target,doc)
        assert not target.locator('#restore-replace-ack').is_checked()
        target.locator('#restore-replace-ack').check();target.locator('#confirm-restore').click()
        assert read_bookings(target)==doc['data']['reservations']
    run_booking_test('STEP8 競合停止後の同一ファイル再選択・新たな確認で復元',reselect_after_conflict)

    def real_backup_roundtrip(target, _):
        seed(target,41);original=read_bookings(target);admin_backup(target)
        target.locator('#admin-next').click()
        target.locator('#admin-search').fill('該当なし')
        target.locator('#save-backup').click()
        with target.expect_download() as pending:target.locator('#confirm-backup').click()
        downloaded=pending.value
        assert downloaded.failure() is None
        data=Path(downloaded.path()).read_bytes()
        assert json.loads(data)['data']['reservations']==original
        target.evaluate('localStorage.removeItem(BookingStorage.key)')
        target.reload()
        assert read_bookings(target)==[] and target.evaluate('icsStatus()')=='unloaded'
        target.locator('#open-restore').click()
        target.locator('#restore-file').set_input_files({'name':downloaded.suggested_filename,'mimeType':'application/json','buffer':data})
        target.wait_for_function("document.getElementById('restore-count').textContent.includes('検証済み')")
        # OSファイル選択だけの中止イベントは、外側の復元ダイアログのEscとは区別。
        target.locator('#restore-file').dispatch_event('cancel')
        assert target.locator('#restore-dialog').evaluate('(e)=>e.open')
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
        target.locator('#confirm-restore').click()
        assert read_bookings(target)==original
        target.reload();assert read_bookings(target)==original
        assert '全42件' in target.locator('#admin-range').inner_text()
    run_booking_test('STEP8 実バックアップ→保存領域削除→実ファイル復元・選択中止とEscの区別',real_backup_roundtrip)


    # STEP 8 Medium修正: UTF-8サイズの共通上限と巨大な文字列の早期拒否。
    for delta in [-1,0,1]:
        def json_size_boundary(target, _, delta=delta):
            raw=seed(target,1);doc=backup_document(read_bookings(target))
            limit=target.evaluate('ReservationBackup.maxBytes');assert limit==5*1024*1024
            source=json.dumps(doc,ensure_ascii=False)
            source+=' '*(limit+delta-len(source.encode('utf-8')))
            assert len(source.encode('utf-8'))==limit+delta
            admin_backup(target);target.locator('#open-restore').click()
            target.evaluate("""()=>{window.ReaderClass=FileReader;window.readerStarts=0;
              FileReader=class extends ReaderClass{readAsArrayBuffer(f){readerStarts++;return super.readAsArrayBuffer(f)}};}""")
            restore_file(target,source)
            if delta<=0:
                assert '検証済み' in target.locator('#restore-count').inner_text()
                assert target.evaluate('readerStarts')==1
                assert not target.locator('#restore-error').inner_text()
                assert target.locator('#confirm-restore').is_disabled()
            else:
                assert '5MiB' in target.locator('#restore-error').inner_text()
                assert target.evaluate('readerStarts')==0
                assert target.locator('#confirm-restore').is_disabled()
                restore_file(target,doc)
                assert target.evaluate('readerStarts')==1
                assert '検証済み' in target.locator('#restore-count').inner_text()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
            target.locator('#restore-dialog').press('Escape');assert_focus(target,'#open-restore')
        run_booking_test(f'STEP8 Medium UTF-8上限{delta:+}バイト・Reader開始/拒否・復帰・Esc',json_size_boundary)

    for case in ['missing','null','nan','infinity','negative','fraction','string','throws']:
        def invalid_file_size(target, _, case=case):
            raw=seed(target,1);admin_backup(target);target.locator('#open-restore').click()
            target.evaluate("""kind=>{window.startedReaders=0;FileReader=class{constructor(){startedReaders++}};
              const sizes={null:null,nan:NaN,infinity:Infinity,negative:-1,fraction:0.5,string:'123'};
              const f={name:'invalid-size.json'};
              if(kind==='throws')Object.defineProperty(f,'size',{get(){throw Error('not readable')}});
              else if(kind!=='missing')f.size=sizes[kind];
              const input=document.getElementById('restore-file');Object.defineProperty(input,'files',{configurable:true,get:()=>[f]});
              input.dispatchEvent(new Event('change'));}""",case)
            assert target.evaluate('startedReaders')==0
            assert 'サイズを確認できません' in target.locator('#restore-error').inner_text()
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        run_booking_test(f'STEP8 Medium 不正/取得不能なfile.sizeを読み込み前に拒否 {case}',invalid_file_size)

    def guard_direct_parse(target, _):
        result=target.evaluate("""()=>{const realParse=JSON.parse,realEncode=TextEncoder.prototype.encode;let parses=0,encodes=0,message='';
          JSON.parse=()=>{parses++;throw Error('unexpected parse')};TextEncoder.prototype.encode=()=>{encodes++;throw Error('unexpected encode')};
          try{ReservationBackup.parse(' '.repeat(ReservationBackup.maxBytes+1))}catch(e){message=e.message}
          finally{JSON.parse=realParse;TextEncoder.prototype.encode=realEncode}
          return {parses,encodes,message};}""")
        assert result['parses']==0 and result['encodes']==0 and '5MiB' in result['message']
    run_booking_test('STEP8 Medium 直接parseも巨大な文字列はエンコード/JSON解析前に拒否',guard_direct_parse)

    def reader_size_mismatch(target, _):
        raw=seed(target,1);doc=backup_document(read_bookings(target));admin_backup(target);target.locator('#open-restore').click()
        target.evaluate("""()=>{window.decodeCount=0;const decode=TextDecoder.prototype.decode;
          TextDecoder.prototype.decode=function(...args){decodeCount++;return decode.apply(this,args)};
          FileReader=class{readAsArrayBuffer(){this.result=new ArrayBuffer(ReservationBackup.maxBytes+1);this.onload()}};}""")
        restore_file(target,doc)
        assert '5MiB' in target.locator('#restore-error').inner_text()
        assert target.evaluate('decodeCount')==0
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
    run_booking_test('STEP8 Medium 読み込み結果が上限超過ならデコード前にも拒否',reader_size_mismatch)

    def giant_input_early(target, _):
        result=target.evaluate("""()=>{const huge='A'.repeat(64*1024*1024);const from=Array.from,create=document.createElement;
          let hugeArrays=0,inputs=0;const messages=[];
          Array.from=function(v,...args){if(typeof v==='string'&&v.length>200){hugeArrays++;throw Error('large allocation')}return from.call(this,v,...args)};
          document.createElement=function(tag,...args){if(tag==='input')inputs++;return create.call(this,tag,...args)};
          try{for(const [name,email] of [[huge,'a@example.com'],['正常な氏名',huge]]){try{Reservations.input(name,email)}catch(e){messages.push(e.message)}}}
          finally{Array.from=from;document.createElement=create}
          return {hugeArrays,inputs,messages};}""")
        assert result['hugeArrays']==0 and result['inputs']==0
        assert '氏名' in result['messages'][0] and 'メール' in result['messages'][1]
    run_booking_test('STEP8 Medium 64MiB文字列を1回だけ生成・氏名の巨大配列/メールDOM設定を回避',giant_input_early)

    for name,valid in [('日'*100,True),('🙂'*100,True),('日'*99+'🙂',True),('A'*101,False),('🙂'*101,False)]:
        def unicode_input(target, _, name=name, valid=valid):
            seed(target,1)
            result=target.evaluate("""name=>{try{const normalized=Reservations.input('  '+name+'  ',' a@example.com ');
              const items=BookingStorage.read();items[0].name=normalized.name;
              return {name:ReservationBackup.parse(ReservationBackup.serialize(items))[0].name};}catch(e){return {error:e.message}}}""",name)
            if valid:assert result['name']==name
            else:assert '氏名' in result['error']
        run_booking_test(f'STEP8 Medium 日本語/絵文字のUnicode境界 codepoints={len(name)} UTF16={len(name.encode("utf-16-le"))//2} valid={valid}',unicode_input)

    for length in [254,255]:
        def email_length(target, _, length=length):
            email='a'*64+'@'+'b'*63+'.'+'c'*63+'.'+'d'*61
            if length==255:email='a'+email
            result=target.evaluate("""email=>{let inputs=0;const create=document.createElement;
              document.createElement=function(tag,...args){if(tag==='input')inputs++;return create.call(this,tag,...args)};
              try{return {email:Reservations.input('正常🙂',email).email,inputs}}catch(e){return {error:e.message,inputs}}
              finally{document.createElement=create}}""",email)
            if length==254:assert result['email']==email and result['inputs']==1
            else:assert 'メール' in result['error'] and result['inputs']==0
        run_booking_test(f'STEP8 Medium メール{length}文字・DOM検証前の上限',email_length)

    def own_backup_size_limit(target, _):
        seed(target,1)
        # 正常な予約を一度だけ組み立て、氏名/IDの許容長内で正確なUTF-8サイズに合わせる。
        expected_count=target.evaluate("""()=>{const base=BookingStorage.read()[0],limit=ReservationBackup.maxBytes;
          const items=Array.from({length:Math.floor(limit/400)},(_,i)=>({...base,id:'sized-'+i,name:'A',email:'a@example.com',status:'cancelled',cancelledAt:2}));
          const doc=ReservationBackup.create(items);let remaining=limit-new TextEncoder().encode(JSON.stringify(doc,null,2)).length;
          if(remaining<0)throw Error('fixture is too large');
          for(const item of items){let n=Math.min(99,remaining);item.name+='A'.repeat(n);remaining-=n;
            n=Math.min(100-item.id.length,remaining);item.id+='i'.repeat(n);remaining-=n;if(!remaining)break;}
          if(remaining)throw Error('fixture cannot reach boundary');
          const source=ReservationBackup.serialize(items,Date.parse(doc.exportedAt));
          if(new TextEncoder().encode(source).length!==limit)throw Error('wrong fixture size');
          BookingStorage.write(items);reloadReservations();return items.length;}""")
        admin_backup(target);target.locator('#save-backup').click()
        with target.expect_download() as pending:target.locator('#confirm-backup').click()
        dl=pending.value;assert dl.failure() is None;data=Path(dl.path()).read_bytes()
        assert len(data)==target.evaluate('ReservationBackup.maxBytes')
        expected=json.loads(data)['data']['reservations'];assert len(expected)==expected_count
        target.evaluate('localStorage.removeItem(BookingStorage.key)');target.reload()
        restore_file(target,data.decode('utf-8'))
        assert target.locator('#confirm-restore').is_enabled()
        write_count(target);target.locator('#confirm-restore').click()
        assert target.evaluate('backupWrites')==1 and read_bookings(target)==expected
        # 1バイトだけ増やした正常データは全件出力を停止し、切り捨てない。
        target.evaluate("""()=>{const items=BookingStorage.read();items.find(r=>r.name.length<100).name+='A';BookingStorage.write(items);reloadReservations();
          window.backupURLs=0;URL.createObjectURL=()=>{backupURLs++;throw Error('unexpected download')};}""")
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        target.locator('#save-backup').click();target.locator('#confirm-backup').click()
        assert '5MiB' in target.locator('#backup-error').inner_text()
        assert target.evaluate('backupURLs')==0 and target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        target.locator('#backup-dialog').press('Escape');assert_focus(target,'#save-backup')
    run_booking_test('STEP8 Medium 上限ちょうどの自アプリ実出力→復元・出力1バイト超過は全件停止',own_backup_size_limit)

    # STEP9 第1段階: 保存時の受付期限だけを追加。検索・UIタイマーは後続段階。
    def deadline_predicate(target, _):
        assert target.evaluate('''() => {
          const start=Calendar.slotRange(dateAt(0),2).start;
          return [-1,0,1].map(delta=>Reservations.canAcceptStart(start,start-3600000+delta));
        }''') == [True, True, False]
        assert target.evaluate('''() => [NaN,Infinity,null,'123',1.5].every(
          value=>!Reservations.canAcceptStart(value,0)&&!Reservations.canAcceptStart(7200000,value))''')
    run_booking_test('STEP9 共通受付期限・1ms境界・不正時刻', deadline_predicate)

    for prefix in ['booking', 'reschedule']:
        for delta in [-1, 0, 1]:
            def deadline_boundary(target, _, prefix=prefix, delta=delta):
                prepare_context(target, prefix)
                before = read_bookings(target)
                raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
                write_count(target)
                target.evaluate('''delta=>{window.deadlineNow=heldOptions.start-3600000+delta;
                  Date.now=()=>deadlineNow;}''', delta)
                result = direct_save(target, prefix)
                assert result['saved'] == (delta <= 0), result
                assert target.evaluate('backupWrites') == (1 if delta <= 0 else 0)
                if delta > 0:
                    assert '1時間前' in result['message']
                    assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
                else:
                    after = read_bookings(target)
                    if prefix == 'booking':
                        assert len(after) == len(before) + 1 and after[:-1] == before
                    else:
                        assert len(after) == len(before)
                        changed = after[0]
                        assert changed['start'] == target.evaluate('heldOptions.start')
                        assert {k:v for k,v in changed.items() if k not in ['start','end']} == {
                            k:v for k,v in before[0].items() if k not in ['start','end']}
                        assert after[1:] == before[1:]
                    assert not direct_save(target, prefix)['saved'] # 成功トークンの再利用禁止。
                    assert target.evaluate('backupWrites') == 1
            run_booking_test(f'STEP9 直接保存の受付期限 {prefix} now差分={delta}ms', deadline_boundary)

        for phase in ['validate', 'serialize']:
            def deadline_during_write(target, _, prefix=prefix, phase=phase):
                prepare_context(target, prefix)
                if prefix == 'booking':
                    target.locator('#customer-name').fill('期限テスト')
                    target.locator('#customer-email').fill('deadline@example.com')
                target.evaluate("localStorage.setItem('step9-other','保持')")
                raw = target.evaluate('localStorage.getItem(BookingStorage.key)')
                write_count(target)
                target.evaluate('''phase=>{
                  window.deadlineNow=heldOptions.start-3600000;
                  Date.now=()=>deadlineNow;
                  const write=BookingStorage.write;
                  window.expiredDuringWrite=false;
                  BookingStorage.write=(items,options)=>{
                    const validate=Reservations.validateData, stringify=JSON.stringify;
                    const expire=()=>{expiredDuringWrite=true;deadlineNow+=1;};
                    if(phase==='validate') Reservations.validateData=data=>{
                      const result=validate(data);expire();return result;
                    };
                    else JSON.stringify=(...args)=>{
                      const result=stringify(...args);expire();return result;
                    };
                    try {return write(items,options);}
                    finally {Reservations.validateData=validate;JSON.stringify=stringify;BookingStorage.write=write;}
                  };
                }''', phase)
                target.locator(f'#confirm-{prefix}').click()
                error = '#booking-error' if prefix == 'booking' else '#reschedule-error'
                dialog = '#reservation-dialog' if prefix == 'booking' else '#reschedule-dialog'
                assert '1時間前' in target.locator(error).inner_text()
                assert target.locator(dialog).evaluate('(el)=>el.open')
                assert target.evaluate('expiredDuringWrite')
                assert target.evaluate('backupWrites') == 0
                assert target.evaluate('localStorage.getItem(BookingStorage.key)') == raw
                assert target.evaluate("localStorage.getItem('step9-other')") == '保持'
                assert not target.locator('#operation-status').inner_text()
                if prefix == 'booking':
                    assert target.locator('#customer-name').input_value() == '期限テスト'
                # 保存拒否では操作トークンを消費しない。同じcontextを期限内に戻して再試行。
                target.evaluate('deadlineNow=heldOptions.start-3600000')
                assert direct_save(target, prefix)['saved']
                assert target.evaluate('backupWrites') == 1
            run_booking_test(f'STEP9 {phase}中の期限超過・setItemゼロ・入力保持・再試行 {prefix}', deadline_during_write)

    def deadline_history_compatibility(target, _):
        seed(target, 1)
        original = read_bookings(target)
        target.evaluate('Date.now=()=>Date.UTC(2026,6,10)')
        assert target.evaluate('Reservations.validateData({version:1,reservations:BookingStorage.read()})') == original
        assert not target.evaluate('Reservations.canAcceptStart(BookingStorage.read()[0].start)')
        source = target.evaluate('ReservationBackup.serialize(BookingStorage.read())')
        target.evaluate('localStorage.removeItem(BookingStorage.key);reloadReservations()')
        restore_file(target, source)
        write_count(target)
        target.locator('#confirm-restore').click()
        assert target.evaluate('backupWrites') == 1 and read_bookings(target) == original
        target.reload()
        assert read_bookings(target) == original
        assert target.evaluate('''() => {const items=BookingStorage.read();
          return ReservationExport.csv(items).includes(items[0].id);}''')
        target.evaluate('reservations=Reservations.cancel(BookingStorage.read()[0].id)')
        assert read_bookings(target)[0]['status'] == 'cancelled'
        assert read_bookings(target)[1] == original[1]
    run_booking_test('STEP9 期限切れ履歴の全件検証・JSON復元/再読込・CSV・取消互換', deadline_history_compatibility)

    # STEP9 第2段階: HTMLには接続せず、計算モジュールだけをテスト画面へ読み込む。
    def run_search_test(label, callback, timezone_id='America/Los_Angeles'):
        def isolated_search(target, context):
            target.add_script_tag(path=str(ROOT / 'js/availability-search.js'))
            callback(target, context)
        run_booking_test(label, isolated_search, timezone_id)

    def search_result(target, start='2026-06-29', end='2026-06-29', now='2026-06-28T15:00:00Z'):
        return target.evaluate('''args=>AvailabilitySearch.calculate({
          criteria:{startDate:args.start,endDate:args.end},now:Date.parse(args.now),
          icsStatus:'unloaded',reservations:[]})''', {'start':start,'end':end,'now':now})

    for length in [1,7,8,14,15]:
        def period_length(target, _, length=length):
            end = (datetime(2026,6,29)+timedelta(days=length-1)).strftime('%Y-%m-%d')
            if length == 15:
                try: search_result(target, end=end)
                except Exception as error: assert '14暦日' in str(error)
                else: raise AssertionError('15日が受理された')
                return
            result=search_result(target,end=end)
            assert result['criteria']['dayCount']==length and len(result['days'])==length
            assert result['days'][0]['date']=='2026-06-29' and result['days'][-1]['date']==end
            assert result['total']==sum(day['count'] for day in result['days'])
        run_search_test(f'STEP9検索 両端を含む期間 {length}暦日',period_length)

    for start,end in [('', '2026-06-29'),('2026-06-29',''),('2026-06-28','2026-06-29'),
                      ('2026-06-30','2026-06-29'),('2026-02-30','2026-03-01'),
                      ('2026-13-01','2026-13-02'),('2026-06-00','2026-06-29'),
                      ('2026-6-29','2026-06-29'),('bad','bad'),('2025-02-29','2025-03-01')]:
        def invalid_search(target, _, start=start, end=end):
            result=target.evaluate('''args=>{
              try {AvailabilitySearch.calculate({criteria:{startDate:args[0],endDate:args[1]},
                now:Date.parse('2026-06-28T15:00:00Z'),icsStatus:'unloaded',reservations:[]});return '';}
              catch(error){return error.message;}
            }''',[start,end])
            assert result
        run_search_test(f'STEP9検索 不正条件拒否 {start!r}/{end!r}',invalid_search)

    for timezone_id in ['Asia/Tokyo','America/Los_Angeles']:
        for now,start,end in [('2026-12-04T14:59:59.999Z','2026-12-05','2026-12-18'),
                              ('2026-12-04T15:00:00Z','2026-12-06','2026-12-19'),
                              ('2026-12-30T15:00:00Z','2027-01-01','2027-01-14'),
                              ('2028-02-27T15:00:00Z','2028-02-29','2028-03-13')]:
            def initial_search_period(target, _, now=now, start=start, end=end):
                result=target.evaluate('value=>AvailabilitySearch.defaultPeriod(Date.parse(value))',now)
                assert result=={'startDate':start,'endDate':end}
                result=search_result(target,start,end,now)
                assert result['criteria']['dayCount']==14
            run_search_test(f'STEP9検索 初期期間/JST境界 {timezone_id}/{now}',initial_search_period,timezone_id)

    for start,end,now in [('2026-06-30','2026-07-02','2026-06-29T15:00:00Z'),
                          ('2026-12-31','2027-01-02','2026-12-30T15:00:00Z'),
                          ('2028-02-28','2028-03-01','2028-02-27T15:00:00Z')]:
        def calendar_boundary(target, _, start=start,end=end,now=now):
            result=search_result(target,start,end,now)
            assert result['criteria']['dayCount']==3
            assert [day['date'] for day in result['days']]==[
                (datetime.fromisoformat(start)+timedelta(days=i)).strftime('%Y-%m-%d') for i in range(3)]
        run_search_test(f'STEP9検索 月末/年末/閏日 {start}',calendar_boundary)

    def working_slots(target, _):
        result=search_result(target)
        day=result['days'][0]
        assert day['isBusinessDay'] and day['count']==18 and result['total']==18
        first=int(datetime(2026,6,29,tzinfo=timezone.utc).timestamp()*1000)
        assert day['slots']==[{'start':first+i*1800000,'end':first+(i+1)*1800000} for i in range(18)]
        weekend=search_result(target,'2026-07-04','2026-07-05')
        assert len(weekend['days'])==2 and weekend['total']==0
        assert all(not d['isBusinessDay'] and d['count']==0 and d['slots']==[] for d in weekend['days'])
    run_search_test('STEP9検索 営業18枠・JST/UTC・順序・週末日付保持',working_slots)

    for offset in [-1,0,1]:
        def search_deadline(target, _, offset=offset):
            result=target.evaluate('''offset=>AvailabilitySearch.calculate({
              criteria:{startDate:'2026-06-29',endDate:'2026-06-29'},
              now:Date.UTC(2026,5,29)+offset,icsStatus:'unloaded',reservations:[]})''',offset)
            assert result['total']==(16 if offset<=0 else 15)
            assert result['days'][0]['slots'][0]['start']==int(datetime(2026,6,29,1,tzinfo=timezone.utc).timestamp()*1000)+(0 if offset<=0 else 1800000)
        run_search_test(f'STEP9検索 受付期限の1ms境界 now差分={offset}',search_deadline)

    def search_overlaps(target, _):
        result=target.evaluate('''()=>{
          const date=new Date(Date.UTC(2026,5,29)), range=i=>Calendar.slotRange(date,i);
          const reservations=[{...range(0),status:'confirmed'},{...range(1),status:'cancelled'}];
          const events=[{...range(2),status:'CONFIRMED'},{...range(3),status:'CANCELLED'},
            {start:range(4).start+1,end:range(4).end-1,status:'TENTATIVE'},
            {start:range(0).start-3600000,end:range(0).start,status:'CONFIRMED'},
            {start:range(17).end,end:range(17).end+3600000,status:'CONFIRMED'}];
          return AvailabilitySearch.calculate({criteria:{startDate:'2026-06-29',endDate:'2026-06-29'},
            now:Date.UTC(2026,5,28,15),icsStatus:'ready',reservations,events});
        }''')
        first=int(datetime(2026,6,29,tzinfo=timezone.utc).timestamp()*1000)
        assert result['total']==15
        assert [s['start'] for s in result['days'][0]['slots']]==[first+i*1800000 for i in range(18) if i not in [0,2,4]]
    run_search_test('STEP9検索 確定/取消・ICS/TENTATIVE・部分重複・端点一致',search_overlaps)

    def all_reservations_search(target, _):
        seed(target,42)
        result=target.evaluate('''()=>AvailabilitySearch.calculate({
          criteria:{startDate:'2026-06-29',endDate:'2026-07-01'},now:Date.UTC(2026,5,28,15),
          icsStatus:'unloaded',reservations:BookingStorage.read()})''')
        assert [d['count'] for d in result['days']]==[0,0,12] and result['total']==12
        assert result['days'][2]['slots'][0]['start']==int(datetime(2026,7,1,3,tzinfo=timezone.utc).timestamp()*1000)
    run_search_test('STEP9検索 21件目以降を含む全42確定予約を反映',all_reservations_search)

    def whole_period_total(target, _):
        result=target.evaluate('''()=>{
          const reservations=[];
          for(let i=0;i<14;i++){
            const date=new Date(Date.UTC(2026,5,29+i));
            if([0,6].includes(date.getUTCDay()))continue;
            for(let slot=0;slot<18;slot++)reservations.push({...Calendar.slotRange(date,slot),status:'confirmed'});
          }
          const input={criteria:{startDate:'2026-06-29',endDate:'2026-07-12'},now:Date.UTC(2026,5,28,15),icsStatus:'unloaded'};
          return [AvailabilitySearch.calculate({...input,reservations}),
            AvailabilitySearch.calculate({...input,reservations:reservations.slice(0,90)})];
        }''')
        assert result[0]['total']==0 and len(result[0]['days'])==14
        assert result[1]['total']==90 and sum(d['count'] for d in result[1]['days'][:7])==0
        assert sum(d['count'] for d in result[1]['days'][7:])==90
    run_search_test('STEP9検索 全期間0件と前半0/後半のみ空きの区別',whole_period_total)

    for state in ['unloaded','ready','loading','error']:
        def search_ics_state(target, _, state=state):
            result=target.evaluate('''icsStatus=>AvailabilitySearch.calculate({
              criteria:{startDate:'2026-06-29',endDate:'2026-07-05'},now:Date.UTC(2026,5,28,15),
              icsStatus,reservations:[],events:[{start:Date.UTC(2026,5,28),end:Date.UTC(2026,6,6),status:'CONFIRMED'}]})''',state)
            assert len(result['days'])==7
            if state in ['loading','error']:
                assert result['total'] is None and all(d['count'] is None and not d['slots'] for d in result['days'])
            else: assert result['total']==(0 if state=='ready' else 90)
        run_search_test(f'STEP9検索 ICS状態別の計算結果 {state}',search_ics_state)

    def pure_search(target, _):
        result=target.evaluate('''()=>{
          const criteria=Object.freeze({startDate:'2026-06-29',endDate:'2026-06-29'});
          const reservations=Object.freeze([Object.freeze({...Calendar.slotRange(new Date(Date.UTC(2026,5,29)),0),status:'confirmed'})]);
          const events=Object.freeze([Object.freeze({start:Date.UTC(2026,5,29,1),end:Date.UTC(2026,5,29,1,30),status:'CONFIRMED'})]);
          const before=JSON.stringify({criteria,reservations,events});
          const create=document.createElement, get=Storage.prototype.getItem, set=Storage.prototype.setItem;
          const timeout=window.setTimeout, interval=window.setInterval;
          const forbidden=()=>{throw Error('unexpected DOM/storage/timer access')};
          try{
            document.createElement=forbidden;Storage.prototype.getItem=forbidden;Storage.prototype.setItem=forbidden;
            window.setTimeout=forbidden;window.setInterval=forbidden;
            const result=AvailabilitySearch.calculate({criteria,now:Date.UTC(2026,5,28,15),icsStatus:'ready',reservations,events});
            const unchanged=before===JSON.stringify({criteria,reservations,events});
            result.days[0].slots[0].start=0;
            return {total:result.total,unchanged,afterMutation:before===JSON.stringify({criteria,reservations,events})};
          }finally{document.createElement=create;Storage.prototype.getItem=get;Storage.prototype.setItem=set;window.setTimeout=timeout;window.setInterval=interval;}
        }''')
        assert result=={'total':16,'unchanged':True,'afterMutation':True}
    run_search_test('STEP9検索 入力凍結・結果変更でも入力不変・DOM/保存/タイマー非依存',pure_search)

    def invalid_calculation_data(target, _):
        assert target.evaluate('''()=>{
          const input={criteria:{startDate:'2026-06-29',endDate:'2026-06-29'},now:Date.UTC(2026,5,28,15),icsStatus:'ready',events:[],reservations:[]};
          const cases=[{reservations:null},{reservations:[{start:NaN,end:1,status:'confirmed'}]},
            {reservations:[{start:1,end:2,status:'unknown'}]},{events:null},
            {events:[{start:3,end:2,status:'CONFIRMED'}]},{icsStatus:'unknown'},{now:NaN}];
          return cases.every(value=>{try{AvailabilitySearch.calculate({...input,...value});return false;}catch(e){return true;}});
        }''')
    run_search_test('STEP9検索 不正な判定入力・現在時刻・ICS状態を拒否',invalid_calculation_data)

    # STEP9 第3段階: 手動検索画面・既存予約入力との接続。自動更新は後続段階。
    def search_ui(target, start='2026-06-29', end='2026-06-29'):
        if not target.locator('#availability-panel').is_visible():
            target.locator('#availability-toggle').click()
        target.locator('#availability-start').fill(start)
        target.locator('#availability-end').fill(end)
        target.locator('#availability-form button[type=submit]').click()

    def ui_search_toggle(target, _):
        assert target.locator('#availability-panel').is_hidden()
        target.locator('#availability-toggle').click()
        assert target.locator('#availability-start').input_value()=='2026-06-30'
        assert target.locator('#availability-end').input_value()=='2026-07-13'
        assert target.locator('#availability-results .availability-day').count()==0
        search_ui(target, '2026-07-01', '2026-07-03')
        assert target.locator('.availability-day').count()==3
        target.locator('#availability-toggle').click()
        assert target.locator('#availability-panel').is_hidden()
        assert target.locator('.availability-day').count()==0
        target.locator('#availability-toggle').click()
        assert target.locator('#availability-start').input_value()=='2026-07-01'
        assert target.locator('#availability-end').input_value()=='2026-07-03'
        assert target.locator('#availability-output').is_hidden()
        assert target.locator('#availability-toggle').get_attribute('aria-expanded')=='true'
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
    run_booking_test('STEP9画面 開閉・初回期間・条件保持・再展開で検索しない',ui_search_toggle)

    for length in [1,7,8,14]:
        def ui_search_days(target, _, length=length):
            end=(datetime(2026,6,29)+timedelta(days=length-1)).strftime('%Y-%m-%d')
            search_ui(target,end=end)
            assert target.locator('.availability-day').count()==min(7,length)
            if length>7:
                target.locator('#availability-more').click()
                assert target.locator('.availability-day').count()==length
                assert target.locator('#availability-more').is_hidden()
                assert target.locator('.availability-day').last.get_attribute('data-date')==end
                target.locator('#availability-form button').click()
                assert target.locator('.availability-day').count()==7
                assert target.locator('#availability-more').is_visible()
            else: assert target.locator('#availability-more').is_hidden()
            dates=target.locator('.availability-day').evaluate_all('(els)=>els.map(el=>el.dataset.date)')
            assert dates==sorted(dates)
        run_booking_test(f'STEP9画面 {length}暦日・もっと見る・手動再検索7日',ui_search_days)

    def ui_dirty_and_invalid(target, _):
        search_ui(target)
        target.locator('#availability-end').fill('2026-07-01')
        assert target.locator('#availability-output').is_hidden()
        assert target.locator('.availability-slots button').count()==0
        target.locator('#availability-form button').click()
        assert target.locator('.availability-day').count()==3
        for start,end,message in [('', '2026-07-01','入力'),('2026-06-28','2026-06-29','今日以降'),
                                  ('2026-06-30','2026-06-29','終了日以前'),('2026-06-29','2026-07-13','14暦日')]:
            search_ui(target,start,end)
            assert message in target.locator('#availability-error').inner_text()
            assert target.locator('.availability-day').count()==0
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
    run_booking_test('STEP9画面 条件変更後の消去・未入力/過去/逆転/15日エラー',ui_dirty_and_invalid)

    def ui_zero_and_weekend(target, _):
        search_ui(target,'2026-07-04','2026-07-05')
        assert target.locator('.availability-day').count()==2
        assert target.locator('.availability-day').first.inner_text().endswith('この日は予約を受け付けていません。')
        assert 'ご指定の期間には' in target.locator('#availability-summary').inner_text()
        target.evaluate('''()=>{
          const data=[];
          for(let i=0;i<7;i++){
            const date=new Date(Date.UTC(2026,5,29+i));
            if([0,6].includes(date.getUTCDay()))continue;
            for(let slot=0;slot<18;slot++)data.push({id:`occupied-${i}-${slot}`,name:'予約',email:'a@example.com',
              ...Calendar.slotRange(date,slot),status:'confirmed',createdAt:1,cancelledAt:null});
          } BookingStorage.write(data);
        }''')
        search_ui(target,end='2026-07-12')
        assert 'この日は空いている時間がありません。' in target.locator('.availability-day').first.inner_text()
        assert '期間全体の空き枠：90件' in target.locator('#availability-summary').inner_text()
        assert 'ご指定の期間には' not in target.locator('#availability-summary').inner_text()
    run_booking_test('STEP9画面 土日・日別0件・前半0/後半ありの全体判定',ui_zero_and_weekend)

    for state in ['unloaded','ready','loading','error']:
        def ui_ics_states(target, _, state=state):
            if state=='ready': load_ics(target)
            elif state=='error': load_ics(target,'bad ICS','broken.ics')
            elif state=='loading':
                target.evaluate('''()=>{FileReader=class {readAsText(){}};
                  showSelectedFiles([new File(['pending'],'pending.ics')]);}''')
            search_ui(target,end='2026-07-05')
            summary=target.locator('#availability-summary').inner_text()
            assert target.locator('.availability-day').count()==7
            if state in ['loading','error']:
                assert target.locator('.availability-slots button').count()==0
                assert 'ご指定の期間には' not in summary
                assert 'この日は空いている時間がありません。' not in target.locator('#availability-results').inner_text()
                assert ('予定を確認しています' if state=='loading' else '予定を確認できませんでした') in summary
                if state=='error': assert 'ファイルを選択' in summary
            else:
                assert target.locator('.availability-slots button').count()==88
                assert ('ほかの予定をまだ確認できていないため' if state=='unloaded' else '最新性は保証されません') in summary
        run_booking_test(f'STEP9画面 ICS状態別案内・候補選択可否 {state}',ui_ics_states)

    for failure in ['denied','corrupt']:
        def ui_storage_failure(target, _, failure=failure):
            search_ui(target)
            if failure=='denied':
                target.evaluate("()=>{Storage.prototype.getItem=function(){throw Error('denied')};}")
            else: target.evaluate("localStorage.setItem(BookingStorage.key,'broken')")
            target.locator('#availability-form button').click()
            assert '空き状況を確認できませんでした' in target.locator('#availability-error').inner_text()
            assert target.locator('.availability-slots button').count()==0
            assert target.locator('#availability-output').is_hidden()
            if failure=='corrupt': assert target.evaluate('localStorage.getItem(BookingStorage.key)')=='broken'
        run_booking_test(f'STEP9画面 保存取得失敗で古い候補を消去 {failure}',ui_storage_failure)

    for reason in ['reservation','deadline','ics','loading','error','storage']:
        def ui_click_recheck(target, _, reason=reason):
            search_ui(target)
            button=target.locator('.availability-slots button').first
            start=int(button.get_attribute('data-start'))
            target.evaluate("window.oldCandidate=document.querySelector('.availability-slots button')")
            if reason=='reservation':
                target.evaluate('''start=>BookingStorage.write([{id:'late',name:'別予約',email:'late@example.com',
                  start,end:start+1800000,status:'confirmed',createdAt:1,cancelledAt:null}])''',start)
            elif reason=='deadline': target.clock.run_for(1)
            elif reason=='ics': load_ics(target,event('late-ics',start='20260629T100000',end='20260629T103000'))
            elif reason=='error': load_ics(target,'bad ICS','bad.ics')
            elif reason=='loading':
                target.evaluate("FileReader=class{readAsText(){}};showSelectedFiles([new File(['x'],'x.ics')])")
            else: target.evaluate("()=>{Storage.prototype.getItem=function(){throw Error('denied')};}")
            # STEP9第4段階: ICS通知で候補が消える。保持した旧DOMからの操作も拒否する。
            if reason in ['ics','loading','error']: target.evaluate('oldCandidate.click()')
            else: button.click()
            assert not target.locator('#reservation-dialog').evaluate('(el)=>el.open')
            assert target.locator(f'.availability-slots button[data-start="{start}"]').count()==0
            if reason=='storage': assert '予約情報を確認できませんでした' in target.locator('#availability-error').inner_text()
            elif reason in ['ics','loading','error']:
                expected={'ics':'読み込んだICS予定','loading':'予定を確認しています','error':'予定を確認できませんでした'}[reason]
                assert expected in target.locator('#availability-summary').inner_text()
            else: assert '選択された時間は予約できなくなりました' in target.locator('#availability-notice').inner_text()
        run_booking_test(f'STEP9画面 候補クリック直前の最新状態再判定 {reason}',ui_click_recheck)

    for outcome in ['success','dismiss','escape','close-icon']:
        def ui_search_booking_end(target, _, outcome=outcome):
            target.locator('#next-week').click()
            expected_week=target.locator('#week-label').inner_text()
            search_ui(target,'2026-06-30','2026-07-01')
            first=target.locator('.availability-slots button').first
            start=int(first.get_attribute('data-start'))
            first.click()
            assert target.evaluate('selectedRange.start')==start
            assert '2026年6月30日' in target.locator('#selected-slot').inner_text()
            assert target.locator('#confirm-booking').is_disabled()
            if outcome=='success':
                target.locator('#customer-name').fill('検索から予約')
                target.locator('#customer-email').fill('search@example.com')
                target.locator('#booking-external-ack').check()
                target.locator('#confirm-booking').click()
                assert read_bookings(target)[0]['start']==start
                assert '予約を登録しました' in target.locator('#operation-status').inner_text()
            elif outcome=='dismiss': target.locator('#dismiss-booking').click()
            elif outcome=='escape': target.locator('#reservation-dialog').press('Escape')
            else: target.locator('#reservation-dialog .close-button').click()
            target.locator('#reservation-dialog').wait_for(state='hidden')
            assert target.locator('#availability-panel').is_hidden()
            assert target.locator('#week-label').inner_text()==expected_week
            assert target.locator('#availability-start').input_value()=='2026-06-30'
            assert target.locator('#availability-end').input_value()=='2026-07-01'
            assert_focus(target,'#availability-toggle')
            if outcome!='success': assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
            target.locator('#availability-toggle').click()
            assert target.locator('#availability-output').is_hidden()
        run_booking_test(f'STEP9画面 検索予約の終了・元週/条件/焦点の復帰 {outcome}',ui_search_booking_end)

    for failure in ['input','save','consent']:
        def ui_booking_failure(target, _, failure=failure):
            search_ui(target,'2026-06-30','2026-06-30')
            target.locator('.availability-slots button').first.click()
            target.locator('#customer-name').fill('保持する入力')
            target.locator('#customer-email').fill('search@example.com')
            if failure!='consent': target.locator('#booking-external-ack').check()
            if failure=='input': target.locator('#customer-email').fill('bad')
            if failure=='save': target.evaluate("()=>{Storage.prototype.setItem=function(){throw Error('quota')};}")
            target.locator('#booking-form').evaluate('(form)=>form.requestSubmit()')
            assert target.locator('#booking-error').inner_text()
            assert target.locator('#reservation-dialog').evaluate('(el)=>el.open')
            assert target.locator('#availability-panel').is_visible()
            assert target.locator('#customer-name').input_value()=='保持する入力'
            assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
        run_booking_test(f'STEP9画面 検索経由の失敗は入力保持・保存不変 {failure}',ui_booking_failure)

    def ui_modes(target, _):
        seed(target,1)
        search_ui(target)
        target.locator('#reservation-list .reschedule-button').first.click()
        assert target.locator('#availability-panel').is_hidden()
        assert target.locator('#availability-toggle').is_disabled()
        assert target.locator('.availability-day').count()==0
        target.locator('#stop-reschedule').click()
        assert target.locator('#availability-toggle').is_enabled()
        search_ui(target)
        target.evaluate("location.hash='admin'")
        target.locator('#admin-view').wait_for(state='visible')
        assert target.locator('#availability-panel').is_hidden()
        target.evaluate("location.hash=''")
        target.locator('#booking-view').wait_for(state='visible')
        target.locator('#availability-toggle').click()
        assert target.locator('#availability-start').input_value()=='2026-06-29'
        assert target.locator('#availability-output').is_hidden()
    run_booking_test('STEP9画面 日時変更/管理者モードとの分離・条件保持',ui_modes)

    def ui_direct_calendar(target, _):
        search_ui(target)
        open_booking(target)
        target.locator('#dismiss-booking').click()
        assert target.locator('#availability-panel').is_visible()
        assert target.locator('#availability-output').is_visible()
        assert target.locator('.availability-slots button').count()==16
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
    run_booking_test('STEP9画面 通常カレンダー入力中止に検索専用終了を適用しない',ui_direct_calendar)

    def ui_search_layout(target, _):
        search_ui(target,end='2026-07-12')
        for width in [1440,390]:
            target.set_viewport_size({'width':width,'height':900})
            assert target.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert target.locator('#availability-panel').evaluate('(el)=>el.scrollWidth<=el.clientWidth')
        target.locator('#availability-toggle').focus()
        target.keyboard.press('Tab')
        assert_focus(target,'#availability-start')
        assert target.locator('#availability-results img, #availability-results script').count()==0
    run_booking_test('STEP9画面 1440px/390px・検索入力へのTab・安全なDOM',ui_search_layout)

    # STEP9 第4段階: 時計・イベントを制御し、固定sleepを使わない。
    def track_time_updates(target):
        target.evaluate('''()=>{
          const set=window.setTimeout, clear=window.clearTimeout;
          window.liveTimeUpdates=new Set();window.peakTimeUpdates=0;window.oldTimeCallbacks=[];
          window.setTimeout=(fn,delay,...args)=>{
            if(fn.name!=='tick')return set(fn,delay,...args);
            let id=set(()=>{liveTimeUpdates.delete(id);fn(...args);},delay);
            liveTimeUpdates.add(id);oldTimeCallbacks.push(fn);
            peakTimeUpdates=Math.max(peakTimeUpdates,liveTimeUpdates.size);return id;
          };
          window.clearTimeout=id=>{liveTimeUpdates.delete(id);clear(id);};
        }''')

    def automatic_minute_focus(target, _):
        track_time_updates(target)
        search_ui(target,end='2026-07-12')
        target.locator('#availability-more').click()
        first=target.locator('.availability-slots button').first
        first.focus()
        target.clock.run_for(60000)
        assert target.locator('.availability-day').count()==14
        assert '期間全体の空き枠：177件' in target.locator('#availability-summary').inner_text()
        assert target.evaluate("document.activeElement.matches('.availability-day h4')")
        remaining=target.locator('.availability-slots button').first
        start=remaining.get_attribute('data-start');remaining.focus()
        target.clock.run_for(60000)
        assert target.evaluate('document.activeElement.dataset.start')==start
        assert target.evaluate('peakTimeUpdates')==1
        assert target.evaluate('liveTimeUpdates.size')==1
        target.locator('#availability-toggle').click()
        assert target.evaluate('liveTimeUpdates.size')==0
    run_booking_test('STEP9自動 1分更新・14日展開保持・候補消失/維持の焦点・停止',automatic_minute_focus)

    for prefix in ['booking','reschedule']:
        def automatic_dialog_deadline(target, _, prefix=prefix):
            track_time_updates(target)
            if prefix=='booking': load_ics(target);open_booking(target)
            else: book(target);start_change(target)
            assert target.locator(f'#confirm-{prefix}').is_enabled()
            if prefix=='reschedule': target.clock.run_for(3600000)
            assert target.locator(f'#confirm-{prefix}').is_enabled() # 境界ちょうど。
            target.clock.run_for(1)
            assert target.locator(f'#confirm-{prefix}').is_disabled()
            assert '1時間前' in target.locator(f'#{prefix}-hint').inner_text()
            before=target.evaluate('localStorage.getItem(BookingStorage.key)')
            if prefix=='booking': target.locator('#booking-form').evaluate('(form)=>form.requestSubmit()')
            else: target.locator('#confirm-reschedule').dispatch_event('click')
            assert target.evaluate('localStorage.getItem(BookingStorage.key)')==before
            assert target.evaluate('peakTimeUpdates')==1
            target.locator('#dismiss-booking' if prefix=='booking' else '#dismiss-reschedule').click()
            assert target.evaluate('liveTimeUpdates.size')==0
        run_booking_test(f'STEP9自動 検索なしのダイアログ境界+1ms・保存再確認 {prefix}',automatic_dialog_deadline)

    def shared_timer_modal(target, _):
        track_time_updates(target)
        search_ui(target)
        open_booking(target) # 通常カレンダー経由。検索を閉じない。
        target.locator('#customer-name').focus()
        target.clock.run_for(60000)
        assert '期間全体の空き枠：15件' in target.locator('#availability-summary').inner_text()
        assert_focus(target,'#customer-name')
        assert target.locator('#confirm-booking').is_disabled()
        assert target.evaluate('peakTimeUpdates')==1
        target.locator('#dismiss-booking').click()
        assert target.evaluate('liveTimeUpdates.size')==1
        target.locator('#availability-toggle').click()
        assert target.evaluate('liveTimeUpdates.size')==0
        target.evaluate('oldTimeCallbacks.forEach(fn=>fn())')
        assert target.evaluate('liveTimeUpdates.size')==0
    run_booking_test('STEP9自動 検索/ダイアログ共通1本・背後へ焦点移動なし・旧callback無視',shared_timer_modal)

    def same_page_changes(target, _):
        search_ui(target)
        load_ics(target)
        open_booking(target)
        target.locator('#confirm-booking').click()
        assert '期間全体の空き枠：15件' in target.locator('#availability-summary').inner_text()
        target.locator('#reservation-list .cancel-reservation-button').click()
        target.locator('#confirm-cancel').click()
        assert '期間全体の空き枠：16件' in target.locator('#availability-summary').inner_text()
        # 日時変更はモード開始で検索を閉じる。保存後の再検索が最新日時を使うことを確認。
        book(target)
        start_change(target)
        target.locator('#confirm-reschedule').click()
        assert target.locator('#availability-panel').is_hidden()
        search_ui(target)
        start=int(datetime(2026,6,29,1,tzinfo=timezone.utc).timestamp()*1000)
        assert target.locator(f'.availability-slots button[data-start="{start}"]').count()==1
        assert target.locator(f'.availability-slots button[data-start="{start+3600000}"]').count()==0
    run_booking_test('STEP9自動 同一画面の登録/取消の再計算・変更終了後の最新日時',same_page_changes)

    for operation in ['register','cancel','reschedule']:
        def real_tab_search_update(target, context, operation=operation):
            start=int(datetime(2026,6,29,1,tzinfo=timezone.utc).timestamp()*1000)
            if operation!='register':
                target.evaluate('''start=>{BookingStorage.write([{id:'shared',name:'共有',email:'shared@example.com',
                  start,end:start+1800000,status:'confirmed',createdAt:1,cancelledAt:null}]);reloadReservations();}''',start)
            search_ui(target)
            other=context.new_page();freeze(other);other.goto(url)
            if operation=='register':
                other.evaluate('''start=>BookingStorage.write([{id:'shared',name:'共有',email:'shared@example.com',
                  start,end:start+1800000,status:'confirmed',createdAt:1,cancelledAt:null}])''',start)
            elif operation=='cancel': other.evaluate("Reservations.cancel('shared')")
            else:
                other.evaluate('''()=>{const items=BookingStorage.read();items[0].start+=3600000;items[0].end+=3600000;BookingStorage.write(items);}''')
            expected=0 if operation=='register' else 1
            target.wait_for_function('''args=>document.querySelectorAll(`.availability-slots button[data-start="${args.start}"]`).length===args.expected''',arg={'start':start,'expected':expected})
            if operation=='reschedule':
                assert target.locator(f'.availability-slots button[data-start="{start+3600000}"]').count()==0
            other.close()
        run_booking_test(f'STEP9自動 実別タブの保存更新を全予約で反映 {operation}',real_tab_search_update)

    def automatic_read_failure(target, _):
        track_time_updates(target)
        search_ui(target)
        target.locator('.availability-slots button').first.focus()
        target.evaluate('''()=>{window.realGet=Storage.prototype.getItem;
          Storage.prototype.getItem=function(){throw Error('denied')};
          window.dispatchEvent(new StorageEvent('storage',{key:BookingStorage.key}));}''')
        assert target.locator('.availability-day').count()==0
        assert_focus(target,'#availability-error')
        assert target.evaluate('liveTimeUpdates.size')==0
        target.evaluate("()=>{Storage.prototype.getItem=realGet;window.dispatchEvent(new Event('focus'));}")
        assert target.locator('#availability-output').is_hidden() # 自動復旧で古い条件を再開しない。
        target.locator('#availability-form button').click()
        assert target.locator('.availability-slots button').count()==16
    run_booking_test('STEP9自動 読取失敗で候補消去・エラー焦点・停止・手動再開',automatic_read_failure)

    def closed_dirty_no_search(target, _):
        search_ui(target)
        target.locator('#availability-end').fill('2026-07-01')
        target.evaluate('''()=>{const read=BookingStorage.read;window.searchReads=0;
          BookingStorage.read=()=>{searchReads++;return read();};}''')
        load_ics(target)
        target.evaluate("window.dispatchEvent(new Event('focus'))")
        target.clock.run_for(120000)
        assert target.evaluate('searchReads')==0
        assert target.locator('#availability-output').is_hidden()
        target.locator('#availability-toggle').click()
        target.evaluate("document.getElementById('clear-files').click();window.dispatchEvent(new Event('pageshow'))")
        assert target.evaluate('searchReads')==0
        assert target.locator('#availability-panel').is_hidden()
    run_booking_test('STEP9自動 条件変更後/閉鎖後はICS・復帰・時刻で検索を再開しない',closed_dirty_no_search)

    def automatic_ics_states(target, _):
        search_ui(target,end='2026-07-12')
        target.locator('#availability-more').click()
        load_ics(target,event('busy',start='20260629T100000',end='20260629T103000'))
        assert target.locator('.availability-day').count()==14
        assert '期間全体の空き枠：177件' in target.locator('#availability-summary').inner_text()
        load_ics(target,'bad','bad.ics')
        assert '予定を確認できませんでした' in target.locator('#availability-summary').inner_text()
        assert target.locator('.availability-slots button').count()==0
        assert target.evaluate('importedEvents.size')==1
        assert 'ご指定の期間には' not in target.locator('#availability-summary').inner_text()
        load_ics(target) # 正常に復帰しても、先の正常な予定は保持。
        assert '期間全体の空き枠：177件' in target.locator('#availability-summary').inner_text()
        target.locator('#clear-files').click()
        assert 'ほかの予定をまだ' in target.locator('#availability-summary').inner_text()
        assert '期間全体の空き枠：178件' in target.locator('#availability-summary').inner_text()
    run_booking_test('STEP9自動 ICS成功/追加エラー/正常復帰/クリア・既存予定/展開保持',automatic_ics_states)

    for transition in ['multiple','clear-late-load','clear-late-error']:
        def controlled_ics_notifications(target, _, transition=transition):
            search_ui(target)
            target.evaluate('''()=>{window.pendingReaders=[];FileReader=class{
              readAsText(file){this.file=file;pendingReaders.push(this);}
              abort(){this.onabort?.();}
            };}''')
            target.evaluate("showSelectedFiles([new File(['first'],'first.ics'),new File(['second'],'second.ics')])")
            target.wait_for_function('pendingReaders.length===1')
            assert '予定を確認しています' in target.locator('#availability-summary').inner_text()
            assert target.locator('.availability-slots button').count()==0
            if transition=='multiple':
                target.evaluate('source=>{pendingReaders[0].result=source;pendingReaders[0].onload();}',event('same',start='20260629T100000',end='20260629T103000'))
                target.wait_for_function('pendingReaders.length===2')
                assert target.evaluate('pendingImports')==1
                assert target.locator('.availability-slots button').count()==0
                target.evaluate('source=>{pendingReaders[1].result=source;pendingReaders[1].onload();}',event('same',start='20260629T110000',end='20260629T113000'))
                target.evaluate('async()=>{await importQueue}')
                assert target.evaluate('pendingImports')==0 and target.evaluate('importedEvents.size')==1
                assert '期間全体の空き枠：15件' in target.locator('#availability-summary').inner_text()
            else:
                target.locator('#clear-files').click()
                assert target.locator('.availability-slots button').count()==16
                target.evaluate("showSelectedFiles([new File(['fresh'],'fresh.ics')])")
                target.wait_for_function('pendingReaders.length===2')
                if transition=='clear-late-error': target.evaluate('pendingReaders[0].onerror()')
                else: target.evaluate("pendingReaders[0].result='bad';pendingReaders[0].onload()")
                assert '予定を確認しています' in target.locator('#availability-summary').inner_text()
                target.evaluate('source=>{pendingReaders[1].result=source;pendingReaders[1].onload();}',empty_ics)
                target.evaluate('async()=>{await importQueue}')
                assert target.evaluate('icsStatus()')=='ready'
                assert target.locator('.availability-slots button').count()==16
                assert target.evaluate('[...importedFiles.keys()]')==['fresh.ics']
        run_booking_test(f'STEP9自動 Reader手動完了・最終pending・旧世代無効 {transition}',controlled_ics_notifications)

    for valid_start in [False,True]:
        def resume_midnight(target, _, valid_start=valid_start):
            track_time_updates(target)
            start='2026-06-30' if valid_start else '2026-06-29'
            search_ui(target,start,'2026-07-02')
            target.evaluate('''()=>{window.testHidden=true;
              Object.defineProperty(document,'hidden',{configurable:true,get:()=>testHidden});
              document.dispatchEvent(new Event('visibilitychange'));}''')
            assert target.evaluate('liveTimeUpdates.size')==0
            target.clock.set_system_time(datetime(2026,6,29,15,tzinfo=timezone.utc))
            target.evaluate('''()=>{testHidden=false;document.dispatchEvent(new Event('visibilitychange'));
              for(let i=0;i<5;i++){window.dispatchEvent(new Event('pageshow'));window.dispatchEvent(new Event('focus'));}}''')
            assert target.locator('#availability-start').input_value()==start
            assert target.evaluate('peakTimeUpdates')==1
            if valid_start:
                assert target.locator('.availability-day').count()==3
                assert target.evaluate('liveTimeUpdates.size')==1
            else:
                assert '日付が変わりました' in target.locator('#availability-error').inner_text()
                assert target.locator('.availability-day').count()==0
                assert target.evaluate('liveTimeUpdates.size')==0
        run_booking_test(f'STEP9自動 hidden/スリープ・JST日付変更・連続復帰 valid={valid_start}',resume_midnight)

    def resume_dialog_only(target, _):
        track_time_updates(target)
        load_ics(target);open_booking(target)
        target.evaluate('''()=>{window.testHidden=true;Object.defineProperty(document,'hidden',{configurable:true,get:()=>testHidden});
          document.dispatchEvent(new Event('visibilitychange'));}''')
        target.clock.set_system_time(datetime(2026,6,29,0,0,0,1000,tzinfo=timezone.utc))
        target.evaluate("()=>{testHidden=false;window.dispatchEvent(new Event('pageshow'));window.dispatchEvent(new Event('focus'));}")
        assert target.locator('#confirm-booking').is_disabled()
        assert '1時間前' in target.locator('#booking-hint').inner_text()
        assert target.evaluate('peakTimeUpdates')==1
        target.locator('#dismiss-booking').click()
        assert target.evaluate('liveTimeUpdates.size')==0
    run_booking_test('STEP9自動 検索なしダイアログの復帰時期限確認・停止',resume_dialog_only)

    def focus_not_stolen(target, _):
        search_ui(target)
        target.locator('#availability-end').focus()
        load_ics(target)
        assert_focus(target,'#availability-end')
        target.locator('#booking-search').focus()
        target.clock.run_for(60000)
        assert_focus(target,'#booking-search')
        target.locator('.availability-slots button').first.click()
        target.locator('#customer-name').focus()
        target.evaluate("()=>{localStorage.setItem(BookingStorage.key,'broken');notifyAvailabilityChanged();}")
        assert target.locator('.availability-day').count()==0
        assert_focus(target,'#customer-name')
        assert target.locator('#reservation-dialog').evaluate('(el)=>el.open')
    run_booking_test('STEP9自動 条件入力・他操作・modalから焦点を奪わない/取得失敗',focus_not_stolen)

    # STEP9 最終品質確認で見つけた境界と、受け入れ条件の補強。
    def quality_calendar_deadline(target, _):
        assert slot(target,0).locator('button').is_disabled()
        assert slot(target,1).locator('button').is_disabled()
        button=slot(target,2).locator('button')
        assert button.is_enabled()
        target.clock.run_for(1)
        button.click() # 描画後に期限が切れても入力へ進まない。
        assert not target.locator('#reservation-dialog').evaluate('(el)=>el.open')
        assert '1時間前' in target.locator('#operation-status').inner_text()
        assert slot(target,2).locator('button').is_disabled()
        assert target.evaluate('localStorage.getItem(BookingStorage.key)') is None
        seed(target,1)
        target.locator('#reservation-list .reschedule-button').first.click()
        assert slot(target,2).locator('button').is_disabled()
        assert slot(target,3).locator('button').is_enabled()
    run_booking_test('STEP9品質 カレンダー/変更先の期限表示・描画後1msのクリック拒否',quality_calendar_deadline)

    for mode in ['booking', 'reschedule']:
        for activation in ['keyboard', 'mouse', 'other-input']:
            def expired_calendar_focus(target, _, mode=mode, activation=activation):
                if mode == 'reschedule':
                    seed(target, 1)
                    target.locator('#reservation-list .reschedule-button').first.click()
                before = target.evaluate('localStorage.getItem(BookingStorage.key)')
                write_count(target)
                button = slot(target, 2).locator('button')
                assert button.is_enabled()
                target.evaluate("window.headingFocuses=0;document.getElementById('calendar-heading').addEventListener('focus',()=>headingFocuses++)")
                if activation == 'keyboard':
                    button.focus()
                elif activation == 'other-input':
                    target.locator('#booking-search').focus()
                target.clock.run_for(1) # 描画時の受付期限ちょうどから1ms超過。
                if activation == 'keyboard':
                    target.keyboard.press('Enter')
                elif activation == 'mouse':
                    button.scroll_into_view_if_needed()
                    box = button.bounding_box()
                    target.mouse.click(box['x'] + box['width']/2, box['y'] + box['height']/2)
                else:
                    button.evaluate('(element)=>element.click()')
                assert not target.locator('#reservation-dialog').evaluate('(element)=>element.open')
                assert not target.locator('#reschedule-dialog').evaluate('(element)=>element.open')
                assert '1時間前' in target.locator('#operation-status').inner_text()
                assert slot(target, 2).locator('button').is_disabled()
                if activation == 'keyboard':
                    assert_focus(target, '#calendar-heading')
                    target.keyboard.press('Tab')
                    assert target.evaluate("document.activeElement.matches('button:enabled')")
                else:
                    assert target.evaluate('headingFocuses') == 0
                    if activation == 'other-input':
                        assert_focus(target, '#booking-search')
                assert target.evaluate('backupWrites') == 0
                assert target.evaluate('localStorage.getItem(BookingStorage.key)') == before
            run_booking_test(f'STEP9 Low 期限切れ枠の焦点復元・保存不変 {mode}/{activation}', expired_calendar_focus)

    for resume_event in [False,True]:
        def clock_rollback(target, _, resume_event=resume_event):
            track_time_updates(target)
            search_ui(target)
            target.clock.set_system_time(datetime(2026,6,28,23,tzinfo=timezone.utc)) # JST8:00へ戻す。
            if resume_event:
                target.evaluate("window.dispatchEvent(new Event('focus'))")
                assert '期間全体の空き枠：18件' in target.locator('#availability-summary').inner_text()
            target.clock.run_for(60000)
            assert '期間全体の空き枠：17件' in target.locator('#availability-summary').inner_text()
            assert target.evaluate('peakTimeUpdates')==1
        run_booking_test(f'STEP9品質 時計の巻き戻り後も1分更新 resume={resume_event}',clock_rollback)

    def quality_search_readonly(target, _):
        seed(target,1)
        raw=target.evaluate('localStorage.getItem(BookingStorage.key)')
        write_count(target)
        search_ui(target,end='2026-07-12')
        target.locator('#availability-more').click()
        load_ics(target,event('readonly',start='20260630T090000',end='20260630T093000'))
        target.clock.run_for(120000)
        target.locator('#clear-files').click()
        target.evaluate("window.dispatchEvent(new Event('focus'));window.dispatchEvent(new Event('pageshow'))")
        assert target.evaluate('backupWrites')==0
        assert target.evaluate('localStorage.getItem(BookingStorage.key)')==raw
        assert target.locator('.availability-day').count()==14
    run_booking_test('STEP9品質 手動/自動/ICS/復帰で保存文字列不変・書込ゼロ',quality_search_readonly)

    def quality_restore_search(target, _):
        search_ui(target,'2026-06-30','2026-06-30')
        start=int(datetime(2026,6,30,tzinfo=timezone.utc).timestamp()*1000)
        item={'id':'restored-search','name':'復元予約','email':'restored@example.com','start':start,
              'end':start+1800000,'status':'confirmed','createdAt':1,'cancelledAt':None}
        restore_file(target,backup_document([item]))
        assert target.locator('#availability-panel').is_hidden()
        target.locator('#confirm-restore').click()
        target.evaluate("location.hash=''")
        target.locator('#booking-view').wait_for(state='visible')
        target.locator('#availability-toggle').click()
        assert target.locator('#availability-output').is_hidden()
        target.locator('#availability-form button').click()
        assert '期間全体の空き枠：17件' in target.locator('#availability-summary').inner_text()
        assert target.locator(f'.availability-slots button[data-start="{start}"]').count()==0
        assert read_bookings(target)==[item]
    run_booking_test('STEP9品質 JSON復元後は旧候補を破棄し全復元予約で再検索',quality_restore_search)

    for width in [1440,390]:
        def quality_keyboard_flow(target, _, width=width):
            target.set_viewport_size({'width':width,'height':900})
            target.locator('#availability-toggle').focus();target.keyboard.press('Enter')
            target.locator('#availability-start').fill('2026-06-30')
            target.locator('#availability-end').fill('2026-07-01')
            target.locator('#availability-form button').focus();target.keyboard.press('Enter')
            assert_focus(target,'#availability-results-heading')
            assert target.evaluate('document.documentElement.scrollWidth<=innerWidth')
            target.locator('#availability-panel').screenshot(path=f'/tmp/step9-quality-{width}.png')
            target.keyboard.press('Tab')
            assert target.evaluate("document.activeElement.matches('.availability-slots button')")
            start=target.evaluate('Number(document.activeElement.dataset.start)')
            target.keyboard.press('Enter')
            target.locator('#customer-name').fill('<img src=x onerror=alert(1)>'+'長'*60)
            target.locator('#customer-email').fill('keyboard@example.com')
            target.locator('#booking-external-ack').focus();target.keyboard.press('Space')
            target.locator('#confirm-booking').focus();target.keyboard.press('Enter')
            assert target.locator('#reservation-dialog').is_hidden()
            assert_focus(target,'#availability-toggle')
            assert read_bookings(target)[0]['start']==start
            assert target.locator('#reservation-list img, #calendar-body img').count()==0
            assert target.evaluate('document.documentElement.scrollWidth<=innerWidth')
        run_booking_test(f'STEP9品質 実ブラウザー検索→予約のキーボード一連操作・長文/XSS {width}px',quality_keyboard_flow)

    def quality_invalid_future_date(target, _):
        for start in ['2027-02-29','2027-02-30']:
            message=target.evaluate('''start=>{
              try{AvailabilitySearch.validateCriteria({startDate:start,endDate:'2027-03-05'},Date.UTC(2026,5,29));return '';}
              catch(e){return e.message;}
            }''',start)
            assert message=='正しい日付を指定してください。'
        result=search_result(target,now='2026-06-29T00:10:00Z')
        assert result['days'][0]['slots'][0]['start']==int(datetime(2026,6,29,1,30,tzinfo=timezone.utc).timestamp()*1000)
    run_booking_test('STEP9品質 将来の存在しない日付を補正しない・9:10の10:00拒否/10:30許可',quality_invalid_future_date)

    def quality_large_search(target, _):
        # 時計はcontext内の全ページに共有されるため、独立した実時計contextで測る。
        benchmark_errors=[]
        with browser.new_context(timezone_id='Asia/Tokyo') as benchmark_context:
            benchmark=benchmark_context.new_page()
            benchmark.on('pageerror',lambda error:benchmark_errors.append(str(error)))
            benchmark.goto(url)
            seed(benchmark,5000)
            metrics=benchmark.evaluate('''()=>{
          const before=localStorage.getItem(BookingStorage.key), begin=performance.now();
          const reservations=BookingStorage.read(), readEnd=performance.now();
          const events=Array.from({length:1000},(_,i)=>({start:Date.UTC(2026,5,29)+i*60000,
            end:Date.UTC(2026,5,29)+i*60000+3600000,status:'CONFIRMED'}));
          const result=AvailabilitySearch.calculate({criteria:{startDate:'2026-06-29',endDate:'2026-07-12'},
            now:Date.UTC(2026,5,29),icsStatus:'ready',events,reservations});
          return {reservations:reservations.length,events:events.length,readMs:readEnd-begin,
            calculateMs:performance.now()-readEnd,days:result.days.length,total:result.total,
            unchanged:before===localStorage.getItem(BookingStorage.key)};
            }''')
        assert not benchmark_errors,benchmark_errors
        assert metrics['reservations']==5001 and metrics['events']==1000
        assert metrics['days']==14 and metrics['total']==0 and metrics['unchanged']
        assert 0<metrics['readMs']<10000 and 0<metrics['calculateMs']<10000 # 固定時計の混入と極端な退行を検出。
        print('STEP9_SEARCH_METRICS '+json.dumps(metrics))
    run_booking_test('STEP9品質 5000確定予約/1000ICSの全件読取・14日計算・保存不変',quality_large_search)

    print(json.dumps({'sample_events': len(events), 'browser_errors': errors, 'passed': len(passed), 'failed': len(failures), 'test_groups': passed, 'failures': failures}, ensure_ascii=False))
    assert not failures, failures

    browser.close()
