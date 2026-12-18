"""G6's proof (contract docs/settings-conversion.md §6, §8): every line the converted pack controls says what 1.x says.

1.x's emails are rendered by the 1.x releases' own code (1.0.1-rc.5 for the one-provider shapes, 1.2.0-rc.4 for the
clinic), in a separate process inside that release's folder, from the same booking facts. Their plain text, with the
booking's values written as gaps, must equal the `before` words of the converted pack line for line; the format 3 email
made from the pack must say exactly the pack's lines, in the same order; a value's form (the amount, the time, the
booking number) differs only as the report's words table says. Runs when the 1.x releases sit beside this one (the
factory's release folder) and is skipped elsewhere.
"""
import html
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import UUID

from appointment_system import message_pack
from tools.format3 import words
from tools.format3.convert import convert

RELEASE = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
OLDER = {'one-provider-meet-six': '1.0.1-rc.5', 'one-provider-meet-five': '1.0.1-rc.5', 'clinic': '1.2.0-rc.4'}
REFERENCE = '6f1c2b9e-4a7d-4e3b-9c21-8d5f0a7b3e64'
JOB = '0b7e5d3c-2a1f-4c6e-8d9b-7a5e3c1f2d40'
START, END = '2026-12-17T04:00:00+00:00', '2026-12-17T04:20:00+00:00'  # 09:30 in India
EARLIER = '2026-12-16T08:30:00+00:00'
MEET_URL = 'https://meet.google.com/abc-defg-hij'
NUMBER = '48271953'
RENDER = r'''
import json,sys
from appointment_system.configuration import configure
data=json.load(sys.stdin)
configure(data['installation'],data['business'])
from appointment_system.email_messages import render_message
print(json.dumps([{k:render_message(job)[k] for k in ('subject','text')} for job in data['jobs']]))
'''


def case(name):
    return json.loads((FIXTURES / (name + '.json')).read_text())


def render_1x(release, fixture, jobs):
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('BOOKING_', 'PYTHON'))}
    environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='.' + os.pathsep + 'engine')
    done = subprocess.run([sys.executable, '-c', RENDER], cwd=RELEASE.parent / release, env=environment, text=True,
                          input=json.dumps({'installation': fixture['installation'], 'business': fixture['saved'],
                                            'jobs': jobs}), capture_output=True, timeout=120)
    if done.returncode:
        raise AssertionError(release + ': ' + done.stderr[-2000:])
    return json.loads(done.stdout)


@unittest.skipUnless(all((RELEASE.parent / r / 'release.json').is_file() for r in set(OLDER.values())),
                     'The 1.x releases beside this one are required.')
class EmailWords(unittest.TestCase):
    def cases(self, name):
        """Every 1.x message the converted pack replaces: (pack kind, state, 1.x job, the 1.x job for the body)."""
        fixture = case(name)
        saved, installation = fixture['saved'], fixture['installation']
        clinic = saved['version'] == 2
        service = saved['services'][0]
        provider = service.get('resource_id', 'default')
        notified = (installation['resource_notifications'][provider] if clinic else installation['sender']['reply_to'])
        out = []
        for pay in (('online', 'direct') if clinic else ('online',)):
            payload = {'reference': REFERENCE, 'service': service['name'], 'starts_at': START, 'ends_at': END,
                       'practice_timezone': saved['timezone'], 'meeting': saved['meeting'],
                       'amount_paise': service['pricing']['amount_paise'], 'currency': 'INR'}
            if clinic:
                payload.update(facts_version=2, payment_method='at_clinic' if pay == 'direct' else 'online',
                               location=saved['location'], display_duration=saved['display_duration'],
                               amount_due_paise=service['pricing']['amount_paise'] if pay == 'direct' else 0,
                               resource_id=provider, resource_name=next(r['name'] for r in saved['resources']
                                                                         if r['id'] == provider))
            moved = dict(payload, change_kind='rescheduled')
            her = 'resource' if clinic else 'client'

            def job(kind, role, body):
                return {'id': JOB, 'kind': kind, 'recipient_role': role,
                        'destination': 'customer@example.test' if role == 'customer' else notified, 'payload': body}
            details = job('booking_details', 'customer', dict(payload, meet_url=MEET_URL))
            first = details if saved['meeting'] == 'google_meet' else job('booking_ack', 'customer', payload)
            out += [('booking', pay, job('booking_ack', 'customer', payload), first),
                    ('moved', pay, job('booking_ack', 'customer', moved), None),
                    ('cancelled', pay, job('booking_cancelled', 'customer', payload), None),
                    ('bookingTeacher', 'email+' + pay if pay == 'online' else 'direct+email',
                     job('booking_ack', her, payload), None),
                    ('movedTeacher', 'email+' + pay if pay == 'online' else 'direct+email', job('booking_ack', her, moved), None),
                    ('cancelledTeacher', 'email+' + pay if pay == 'online' else 'direct+email',
                     job('booking_cancelled', her, payload), None)]
            if pay == 'online':
                out.append(('paymentReview', '-', job('payment_review', her, dict(payload, reference=REFERENCE)), None))
        return fixture, out

    def masked_1x(self, fixture, job, text):
        payload = job['payload']
        from datetime import datetime
        from zoneinfo import ZoneInfo
        start = datetime.fromisoformat(payload['starts_at']).astimezone(ZoneInfo(payload['practice_timezone']))
        amount = payload['amount_paise']
        values = {REFERENCE: '{number}', f'INR {amount // 100:,}.{amount % 100:02d}': '{total}',
                  start.strftime('%d %B %Y at %I:%M %p') + ' (India time)': '{when}', MEET_URL: words.MEET,
                  payload['service']: '{service}'}
        if 'resource_name' in payload:
            values['Doctor: ' + payload['resource_name']] = 'Doctor: {astro}'
        for value in sorted(values, key=len, reverse=True):
            text = text.replace(value, values[value])
        return text.split('\n\n')

    def facts(self, fixture, kind, pay):
        saved = fixture['saved']
        service = saved['services'][0]
        provider = service.get('resource_id', 'default')
        booking = {'service_snapshot': {'names': {'en': service['name']}, 'name': service['name'], 'provider_id': provider,
                                        'provider_names': {'en': 'unused'}, 'duration_minutes': service['duration_minutes'],
                                        'settings_version': 3},
                   'starts_at': START, 'ends_at': END, 'practice_timezone': saved['timezone'],
                   'amount_paise': service['pricing']['amount_paise'], 'booking_number': NUMBER, 'meet_url': MEET_URL,
                   'phone': '+919876543210', 'email': 'customer@example.test', 'full_name': 'Synthetic Customer',
                   'payment_method': 'direct' if pay == 'direct' else 'online'}
        facts = {'format': 3, 'booking': booking, 'contact': {}}
        if kind in ('moved', 'movedTeacher'):
            facts['previous'] = {'starts_at': EARLIER, 'ends_at': EARLIER}
        return facts

    def test_every_controlled_line_says_what_1x_says(self):
        for name, release in OLDER.items():
            fixture, cases = self.cases(name)
            made = convert(fixture['saved'], fixture['installation'], fixture['facts'], counts=fixture['counts'],
                           provider_login=fixture['provider_login'])
            pack = message_pack.parse(made.pack)
            site = words._Site(fixture['saved'], made.document, fixture['installation'])
            lines = {(kind, state): found for kind, state, found, _ in words._messages(site)}
            rendered = render_1x(release, fixture, [c[2] for c in cases] + [c[3] for c in cases if c[3]])
            bodies = iter(rendered[len(cases):])
            for (kind, state, job, body), old in zip(cases, rendered):
                key = (kind, state if kind not in ('booking', 'moved', 'cancelled') else state)
                expected = lines[kind, state]
                with self.subTest(name=name, kind=kind, state=state):
                    text = next(bodies)['text'] if body else old['text']
                    self.assertEqual(self.masked_1x(fixture, job, text),
                                     [line.before for line in expected if line.before is not None])
                    subject = words.SUBJECTS_BEFORE.get(kind, words.SUBJECTS[kind][0])
                    self.assertEqual(old['subject'], subject + ' — ' + fixture['installation']['label'])
                    self.format_3(pack, kind, state, expected, self.facts(fixture, kind, state.split('+')[0]
                                                                          if state != '-' else 'online'), key)

    def format_3(self, pack, kind, state, expected, facts, key):
        spec = pack.kind(kind)
        states = message_pack.state_from_key(spec, state)
        templates = pack.message(kind, 'email', 'en', states)
        values = message_pack.booking_values(pack, facts, 'en', 'email', states, kind)
        made = message_pack.render_email(pack, templates, 'en', values, states, kind_id=kind, facts=facts)
        self.assertEqual(made['text'].split('\n\n'), [message_pack.fill(line.text, values, states) for line in expected])
        for line in expected:
            shown = message_pack.fill(line.text, values, states)
            if line.slot == 'fact':
                label, value = (line.label, shown) if line.label else shown.split(': ', 1)
                self.assertIn(html.escape(label, quote=False), made['html'])
                self.assertIn(html.escape(value, quote=False), made['html'])
            elif line.slot == 'button':
                self.assertIn(html.escape(shown.split(': ', 1)[0], quote=False), made['html'])
                self.assertIn(MEET_URL, made['html'])
            else:
                self.assertIn(html.escape(shown, quote=False), made['html'])
        self.assertEqual(made['reply_to'], None)
        # The value forms the words table names: the same amount and time, written format 3's way.
        self.assertEqual(values['number'], NUMBER[:4] + ' ' + NUMBER[4:])
        self.assertNotIn('.00', values['total'])
        self.assertRegex(values['when'], r'^[1-9][0-9]? December 2026 at [1-9][0-9]?:[0-5][0-9] (AM|PM) \(India time\)$')

    def test_the_team_s_notices_and_the_calendar_words_render(self):
        fixture = case('clinic')
        made = convert(fixture['saved'], fixture['installation'], fixture['facts'], counts=fixture['counts'],
                       provider_login=fixture['provider_login'])
        pack = message_pack.parse(made.pack)
        facts = {'provider': {'id': 'doctor-one', 'names': {'en': 'Doctor One'}}, 'at': START, 'booking_number': NUMBER,
                 'starts_at': START, 'service_names': {'en': 'Clinic visit'}, 'limit': 200}
        for state, sentence in [(s, words.TEAM[s][1]) for s in words.TEAM]:
            states = message_pack.state_from_key(pack.kind('teamNotice'), state)
            templates = pack.message('teamNotice', 'email', 'en', states)
            values = message_pack.team_values(pack, facts, 'en')
            sent = message_pack.render_email(pack, templates, 'en', values, states, kind_id='teamNotice', facts=facts)
            self.assertEqual(sent['text'].split('\n\n')[0], message_pack.fill(sentence, values, states))
            self.assertNotIn('{', sent['text'])
        cal = {pack.templates[k].part: pack.templates[k] for k in pack.index['cal|calendar|en|-']}
        values = {'service': 'Clinic visit', 'number': '4827 1953'}
        self.assertEqual(message_pack.text(pack, cal['gTitle'].text, 'other', 'en', values, {}),
                         'Example Clinic consultation · Clinic visit')
        self.assertEqual(message_pack.text(pack, cal['iDesc'].text, 'other', 'en', values, {}),
                         'Booking reference: 4827 1953')
        UUID(REFERENCE)


if __name__ == '__main__':
    unittest.main()
