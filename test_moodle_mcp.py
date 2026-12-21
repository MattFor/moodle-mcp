import base64
import contextlib
import hashlib
import io
import json
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name('moodle-mcp')
loader = SourceFileLoader('moodle_mcp', str(SCRIPT))
spec = spec_from_loader('moodle_mcp', loader)
assert spec
moodle = module_from_spec(spec)
loader.exec_module(moodle)

TOKEN = 'a' * 32
READ_ONLY = 'r' * 32  # a key whose service has no write functions and no uploads


def sign_in_link(site, passport):
	site_id = hashlib.md5(f'{site}{passport}'.encode()).hexdigest()
	return 'moodlemobile://token=' + base64.b64encode(f'{site_id}:::{TOKEN}:::private'.encode()).decode()


class Terminal(io.StringIO):
	def isatty(self):
		return True


class FakeMoodle(BaseHTTPRequestHandler):
	seen: list = []  # noqa: RUF012
	config: dict | None = {}  # noqa: RUF012

	def do_POST(self):
		raw = self.rfile.read(int(self.headers['Content-Length']))
		site = f'http://127.0.0.1:{self.server.server_port}'
		if self.path == '/lib/ajax/service-nologin.php':
			self.seen.append((self.path, json.loads(raw)))
			found = self.config is not None
			return self.reply(
				[{'error': False, 'data': {'wwwroot': site, **self.config}} if found else {'error': True}]
			)
		if self.path == '/webservice/upload.php':
			fields = {}
			for chunk in raw.split(b'--' + self.headers.get_param('boundary').encode())[1:-1]:
				head, _, body = chunk[2:].partition(b'\r\n\r\n')
				fields[re.search(rb' name="([^"]*)"', head)[1].decode()] = body[:-2]
				if filename := re.search(rb'filename="([^"]*)"', head):
					fields['filename'] = filename[1].decode()
			self.seen.append((self.path, fields))
			if fields['token'] == READ_ONLY.encode():
				return self.reply({'error': 'Web service file upload disabled', 'errorcode': 'upload_disabled'})
			if fields['token'] != TOKEN.encode():
				return self.reply({'error': 'Invalid token', 'errorcode': 'invalidtoken'})
			itemid = int(fields['itemid']) or 555
			return self.reply([{'itemid': itemid, 'filename': fields['filename'], 'filearea': 'draft'}])
		fields = urllib.parse.parse_qsl(raw.decode())
		self.seen.append((self.path, fields))
		form = dict(fields)
		if self.path == '/login/token.php':
			good = (form['username'], form['password']) == ('student', 'secret')
			return self.reply({'token': TOKEN} if good else {'error': 'Invalid login, please try again'})
		if self.path == '/webservice/rest/server.php':
			function = form['wsfunction']
			if form['wstoken'] == READ_ONLY and not re.search(r'_(get|search|list)_', function):
				body = {'exception': 'x', 'errorcode': 'accessexception', 'message': 'Access control exception'}
			elif form['wstoken'] not in (TOKEN, READ_ONLY):
				body = {'exception': 'moodle_exception', 'errorcode': 'invalidtoken', 'message': 'Invalid token'}
			elif function == 'core_course_get_contents':
				body = [
					{
						'name': '<p>Lab <a href="https://x.test/a">one</a></p>',
						'intro': '<p>See<img alt="" src="https://x.test/p.png"/>below</p>',
						'summary': '',
						'timemodified': 1794000000,
					}
				]
			elif function == 'core_webservice_get_site_info':
				body = {'userid': 3, 'fullname': 'Test Student', 'userprivateaccesskey': 'f' * 32}
			elif function in (
				'mod_assign_save_submission',
				'mod_assign_submit_for_grading',
				'mod_forum_add_discussion_post',
			):
				body = []
			else:
				body = {'exception': 'x', 'errorcode': 'accessexception', 'message': 'Access control exception'}
			return self.reply(body)
		if self.path == '/webservice/pluginfile.php/7/mod_resource/content/1/wyk%C5%82ad.pdf':
			return self.reply(b'%PDF-1.7 lecture', 'application/pdf')
		if self.path == '/webservice/pluginfile.php/8/mod_assign/introattachment/0/lab.ipynb':
			return self.reply({'cells': [], 'nbformat': 4})
		return self.reply({'error': 'File not found', 'errorcode': 'filenotfound'})

	def reply(self, body, content_type='application/json'):
		payload = body if isinstance(body, bytes) else json.dumps(body).encode()
		self.send_response(200)
		self.send_header('Content-Type', content_type)
		self.send_header('Content-Length', str(len(payload)))
		self.end_headers()
		self.wfile.write(payload)

	def log_message(self, format, *args):
		pass


class Base(unittest.TestCase):
	def setUp(self):
		self.dir = tempfile.TemporaryDirectory()
		self.addCleanup(self.dir.cleanup)
		self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), FakeMoodle)
		threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
		self.addCleanup(self.httpd.server_close)
		self.addCleanup(self.httpd.shutdown)
		FakeMoodle.seen.clear()
		FakeMoodle.config = {}
		self.site = f'http://127.0.0.1:{self.httpd.server_port}'
		moodle.CONFIG = Path(self.dir.name) / 'config' / 'login.json'
		moodle.CACHE = Path(self.dir.name) / 'cache'
		moodle.APPROVALS = Path(self.dir.name) / 'state' / 'approvals'
		moodle.save(self.site, TOKEN)

	def approve(self, answer='yes'):
		"""Runs `moodle-mcp approve` as if typed in a terminal; returns what it printed."""
		shown = Terminal()
		with (
			mock.patch.object(sys, 'stdin', Terminal()),
			mock.patch.object(sys, 'stdout', shown),
			mock.patch('builtins.input', return_value=answer) as asked,
		):
			moodle.approve()
		self.asked = asked.call_count
		return shown.getvalue()

	def allow(self, *args, tty=True):
		"""Runs `moodle-mcp allow ...`; returns what it printed."""
		shown = Terminal() if tty else io.StringIO()
		stdin = Terminal() if tty else io.StringIO()
		with mock.patch.object(sys, 'stdin', stdin), mock.patch.object(sys, 'stdout', shown):
			moodle.allow(list(args))
		return shown.getvalue()

	def refused(self, run, *args):
		with self.assertRaisesRegex(PermissionError, r'Waiting for the user .*`moodle-mcp approve`'):
			run(*args)


class Pure(Base):
	def test_check(self):
		for name in ('core_course_get_contents', 'core_course_search_courses', 'mod_assign_get_assignments'):
			moodle.check(name, write=False)
		for name in (
			'mod_assign_save_submission',
			'mod_assign_submit_for_grading',
			'core_message_send_instant_messages',
		):
			with self.assertRaisesRegex(ValueError, 'use moodle_write', msg=name):
				moodle.check(name, write=False)
			moodle.check(name, write=True)
		for name in (
			'tool_mobile_get_autologin_key',
			'tool_mobile_get_tokens_for_qr_login',
			'core_auth_request_password_reset',
			'tool_mobile_call_external_functions',
		):
			for write in (False, True):
				with self.assertRaisesRegex(ValueError, 'blocked', msg=name):
					moodle.check(name, write)
		for name in ('core_course_get_contents&wstoken=x', 'Core_get_x', '', None):
			with self.assertRaisesRegex(ValueError, 'Not a web-service function', msg=repr(name)):
				moodle.check(name, write=True)

	def test_flatten(self):
		self.assertEqual(
			list(moodle.flatten({'courseids': [3, 5], 'options': [{'name': 'a', 'value': True}], 'skip': None})),
			[('courseids[0]', '3'), ('courseids[1]', '5'), ('options[0][name]', 'a'), ('options[0][value]', '1')],
		)

	def test_saved_login(self):
		self.assertEqual(moodle.signed_in(), (self.site, TOKEN))
		self.assertEqual(moodle.CONFIG.stat().st_mode & 0o777, 0o600)
		self.assertEqual([p.name for p in moodle.CONFIG.parent.iterdir()], ['login.json'])
		for text in ('', '{}', '[]', '{"site": "x"}'):
			moodle.CONFIG.write_text(text)
			with self.assertRaisesRegex(ValueError, 'Not signed in', msg=text):
				moodle.signed_in()
		moodle.CONFIG.unlink()
		with self.assertRaisesRegex(ValueError, 'Not signed in'):
			moodle.signed_in()

	def test_key_from_link(self):
		link = sign_in_link(self.site, 'p4ss')
		self.assertEqual(moodle.key_from_link(f' {link}\n', self.site, 'p4ss'), TOKEN)
		payload = link.partition('token=')[2]
		quoted = f'"moodlemobile://token={urllib.parse.quote(payload, safe="")}"'
		self.assertEqual(moodle.key_from_link(quoted, self.site, 'p4ss'), TOKEN)
		with self.assertRaisesRegex(ValueError, 'another sign-in'):
			moodle.key_from_link(link, self.site, 'other')
		for junk in ('', 'moodlemobile://token=', 'https://moodle.test/my/', 'moodlemobile://token=!!!'):
			with self.assertRaisesRegex(ValueError, 'not the sign-in link', msg=junk):
				moodle.key_from_link(junk, self.site, 'p4ss')

	def test_login_takes_link_from_browser_or_terminal(self):
		link = 'moodlemobile://token=abc'
		with self.assertRaisesRegex(ValueError, 'waiting'):
			moodle.hand_over(link)
		self.assertEqual(self.receive('', from_browser=link), link)
		self.assertEqual(self.receive(f'\n \n{link}\n'), f'{link}\n')
		self.assertFalse((moodle.CACHE / '.login').exists())

	def test_parse_duration_and_until(self):
		self.assertEqual(moodle.parse_duration('45s'), 45)
		self.assertEqual(moodle.parse_duration('30m'), 1800)
		self.assertEqual(moodle.parse_duration('1H30M'), 5400)
		self.assertEqual(moodle.parse_duration('2d12h'), 216000)
		self.assertEqual(moodle.parse_duration('1w'), 604800)
		for bad in ('', '0m', '0s', '-5m', '30', '1.5h', 'always', 'yes'):
			self.assertIsNone(moodle.parse_duration(bad), msg=bad)
		now = time.time()
		# HH:MM earlier than now rolls forward to tomorrow; later stays today.
		import datetime as dt

		base = dt.datetime.fromtimestamp(now).astimezone()
		ahead = base + dt.timedelta(minutes=10)
		behind = base - dt.timedelta(minutes=10)
		if ahead.date() == base.date():
			got = moodle.parse_until(ahead.strftime('%H:%M'), now=now)
			self.assertTrue(0 < got - now <= 660)
		if behind.date() == base.date():
			got = moodle.parse_until(behind.strftime('%H:%M'), now=now)
			self.assertTrue(85000 < got - now <= 86400)
		future_iso = (base + dt.timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M')
		self.assertGreater(moodle.parse_until(future_iso, now=now), now)
		future_utc = (dt.datetime.fromtimestamp(now, dt.timezone.utc) + dt.timedelta(hours=2)).strftime(
			'%Y-%m-%dT%H:%M:%SZ'
		)
		self.assertGreater(moodle.parse_until(future_utc, now=now), now)
		for bad in ('25:99', 'not-a-time'):
			with self.assertRaisesRegex(ValueError, 'Not a valid time', msg=bad):
				moodle.parse_until(bad, now=now)
		past_iso = (base - dt.timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M')
		with self.assertRaisesRegex(ValueError, 'in the past'):
			moodle.parse_until(past_iso, now=now)
		far_iso = (base + dt.timedelta(days=4000)).strftime('%Y-%m-%dT%H:%M')
		with self.assertRaisesRegex(ValueError, 'too far ahead'):
			moodle.parse_until(far_iso, now=now)

	def receive(self, typed, from_browser=None):
		read_end, write_end = os.pipe()
		os.write(write_end, typed.encode())
		os.close(write_end)
		with os.fdopen(read_end) as stdin, mock.patch.object(sys, 'stdin', stdin):
			if not from_browser:
				return moodle.receive_link()
			received = []
			reader = threading.Thread(target=lambda: received.append(moodle.receive_link()))
			reader.start()
			for _ in range(500):
				try:
					moodle.hand_over(from_browser)
					break
				except ValueError:
					time.sleep(0.01)  # login has not opened the pipe yet
			reader.join(5)
			return received[0]


class Calls(Base):
	def test_read(self):
		result = moodle.tidy(moodle.call('core_course_get_contents', {'courseid': 7}))
		self.assertEqual(result[0]['name'], 'Lab one (https://x.test/a)')
		self.assertEqual(result[0]['intro'], 'See (image https://x.test/p.png) below')
		self.assertNotIn('summary', result[0])
		self.assertRegex(result[0]['timemodified_local'], r'^2026-11-\d\dT\d\d:\d\d[+-]\d\d:\d\d$')
		path, fields = FakeMoodle.seen[0]
		self.assertEqual(path, '/webservice/rest/server.php')
		self.assertIn(('courseid', '7'), fields)
		self.assertIn(('moodlewsrestformat', 'json'), fields)

	def test_write(self):
		args = {'assignmentid': 4, 'acceptsubmissionstatement': True}
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.assertEqual(FakeMoodle.seen, [])
		shown = self.approve()
		self.assertIn(f'Run mod_assign_submit_for_grading on {self.site}', shown)
		self.assertIn('"assignmentid": 4', shown)
		self.assertEqual(moodle.call('mod_assign_submit_for_grading', args, write=True), [])
		self.assertEqual(len(FakeMoodle.seen), 1)
		fields = FakeMoodle.seen[0][1]
		self.assertIn(('assignmentid', '4'), fields)
		self.assertIn(('acceptsubmissionstatement', '1'), fields)
		# One approval runs one call.
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.assertEqual(len(FakeMoodle.seen), 1)

	def test_approval_covers_only_that_call(self):
		args = {'assignmentid': 4, 'acceptsubmissionstatement': 1}
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.approve()
		for function, other in (
			('mod_assign_submit_for_grading', {**args, 'assignmentid': 5}),
			('mod_assign_submit_for_grading', {**args, 'confirm': True}),
			('mod_assign_remove_submission', args),
		):
			self.refused(moodle.call, function, other, True)
		moodle.save('http://127.0.0.1:1', TOKEN)  # same call, other site
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.assertEqual(FakeMoodle.seen, [])
		moodle.save(self.site, TOKEN)
		self.assertEqual(moodle.call('mod_assign_submit_for_grading', args, write=True), [])
		self.assertEqual(len(FakeMoodle.seen), 1)

	def test_approval_needs_the_whole_digest(self):
		real = moodle.digest_of
		with mock.patch.object(moodle, 'digest_of', lambda action: '0' * 16 + real(action)[16:]):
			self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)
			self.approve()
			self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 5}, True)
			self.assertEqual(FakeMoodle.seen, [])
			self.assertIn('"assignmentid": 5', self.approve('no'))

	def test_old_or_denied_approval(self):
		args = {'assignmentid': 4}
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.approve()
		[ticket] = moodle.APPROVALS.glob('*.json')
		record = json.loads(ticket.read_text())
		ticket.write_text(json.dumps({**record, 'decided': time.time() - moodle.APPROVAL_TTL - 1}))
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.assertIsNone(json.loads(ticket.read_text())['approved'])
		self.approve('no')
		with self.assertRaisesRegex(PermissionError, 'denied'):
			moodle.call('mod_assign_submit_for_grading', args, write=True)
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		self.assertEqual(FakeMoodle.seen, [])
		self.assertEqual(self.approve('').count('Denied.'), 1)
		self.assertEqual(self.approve(), 'Nothing waits for approval.\n')
		self.assertEqual(moodle.APPROVALS.stat().st_mode & 0o777, 0o700)

	def test_approve_needs_a_terminal_and_shows_plain_text(self):
		with (
			mock.patch.object(sys, 'stdin', io.StringIO()),
			mock.patch.object(sys, 'stdout', io.StringIO()),
			self.assertRaisesRegex(ValueError, 'needs a terminal'),
			mock.patch('builtins.input') as asked,
		):
			moodle.approve()
		self.assertFalse(asked.called)
		odd = Path(self.dir.name) / 'a\x1b[2J\nb\u202ec.pdf'
		odd.write_bytes(b'x')
		self.refused(moodle.upload, str(odd))
		self.refused(moodle.call, 'core_message_send_instant_messages', {'text': 'hi\x9b31m\x07'}, True)
		shown = self.approve('no')
		self.assertEqual(self.asked, 2)
		self.assertNotRegex(shown, r'[\x00-\x09\x0b-\x1f\x7f-\x9f\u202e]')
		self.assertIn('a?[2J?b?c.pdf', shown)
		self.assertIn('"text": "hi?31m\\u0007"', shown)

	def test_damaged_ticket_does_not_count(self):
		args = {'assignmentid': 4}
		self.refused(moodle.call, 'mod_assign_submit_for_grading', args, True)
		[ticket] = moodle.APPROVALS.glob('*.json')
		record = json.loads(ticket.read_text())
		record['action']['args'] = {'assignmentid': 99}
		ticket.write_text(json.dumps(record))
		self.assertEqual(self.approve(), 'Nothing waits for approval.\n')
		self.assertFalse(ticket.exists())

	def test_read_only_key(self):
		homework = Path(self.dir.name) / 'report.pdf'
		homework.write_bytes(b'%PDF report')
		moodle.save(self.site, READ_ONLY)
		self.assertEqual(moodle.call('core_webservice_get_site_info', {}), {'userid': 3, 'fullname': 'Test Student'})
		self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)
		self.refused(moodle.upload, str(homework))
		self.approve()
		with self.assertRaisesRegex(ValueError, 'accessexception'):
			moodle.call('mod_assign_submit_for_grading', {'assignmentid': 4}, write=True)
		with self.assertRaisesRegex(ValueError, 'upload_disabled'):
			moodle.upload(str(homework))
		self.assertEqual(list(moodle.APPROVALS.glob('*.json')), [])
		self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)
		self.assertEqual(len(FakeMoodle.seen), 3)

	def test_args_cannot_replace_the_function(self):
		names = ('wsfunction', 'wstoken', 'moodlewsrestformat', ' wsfunction', 'wsfunction\0', 'wsfunction[', '', 'a b')
		for name in names:
			for function, write in (('core_webservice_get_site_info', False), ('mod_assign_submit_for_grading', True)):
				with self.assertRaisesRegex(ValueError, 'Not a parameter name'):
					moodle.call(function, {name: 'mod_assign_submit_for_grading'}, write)
		with self.assertRaisesRegex(ValueError, 'must be an object'):
			moodle.call('core_webservice_get_site_info', ['wsfunction'])
		self.assertEqual(FakeMoodle.seen, [])
		# Names inside a value cannot reach our fields.
		self.assertEqual(moodle.call('core_webservice_get_site_info', {'a': {'wsfunction': 'x'}})['userid'], 3)
		sent = [name for name, _ in FakeMoodle.seen[0][1]]
		self.assertEqual(sent, ['a[wsfunction]', *moodle.OUR_FIELDS])

	def test_errors(self):
		with self.assertRaisesRegex(ValueError, 'accessexception: Access control exception'):
			moodle.call('core_user_get_users', {})
		with self.assertRaisesRegex(ValueError, 'use moodle_write'):
			moodle.call('mod_quiz_start_attempt', {'quizid': 1})
		moodle.save(self.site, 'b' * 32)
		with self.assertRaisesRegex(ValueError, f'invalidtoken.*moodle-mcp login {self.site}'):
			moodle.call('core_course_get_contents', {})
		self.assertEqual(len(FakeMoodle.seen), 2)

	def test_upload(self):
		homework = Path(self.dir.name) / 'zadanie 1 ł.pdf'
		homework.write_bytes(b'%PDF homework\r\n--not-a-boundary')
		with self.assertRaisesRegex(ValueError, 'is not a file'):
			moodle.upload('/dev/zero')  # endless
		self.refused(moodle.upload, str(homework))
		self.assertEqual(FakeMoodle.seen, [])
		shown = self.approve()
		self.assertIn(f'Upload a file to {self.site}', shown)
		self.assertIn(f'file:    {homework.resolve()}', shown)
		self.assertIn(f'sha256:  {hashlib.sha256(homework.read_bytes()).hexdigest()}', shown)
		self.assertEqual(moodle.upload(str(homework))[0]['itemid'], 555)
		fields = FakeMoodle.seen[0][1]
		self.assertEqual(fields['filename'], 'zadanie 1 ł.pdf')
		self.assertEqual(
			(fields['file'], fields['filearea'], fields['itemid']), (homework.read_bytes(), b'draft', b'0')
		)
		self.refused(moodle.upload, str(homework), 555)
		self.assertIn('draft:   555', self.approve())
		self.assertEqual(moodle.upload(str(homework), 555)[0]['itemid'], 555)
		self.assertEqual(len(FakeMoodle.seen), 2)
		moodle.save(self.site, 'b' * 32)
		self.refused(moodle.upload, str(homework))
		self.approve()
		with self.assertRaisesRegex(ValueError, 'invalidtoken: Invalid token'):
			moodle.upload(str(homework))
		with self.assertRaises(FileNotFoundError):
			moodle.upload(str(homework.with_name('missing.pdf')))
		self.assertEqual(list(moodle.APPROVALS.glob('*.json')), [])

	def test_upload_approval_covers_only_those_bytes(self):
		homework = Path(self.dir.name) / 'report.pdf'
		homework.write_bytes(b'%PDF draft')
		self.refused(moodle.upload, str(homework))
		self.approve()
		homework.write_bytes(b'%PDF other')
		self.refused(moodle.upload, str(homework))
		link = homework.with_name('link.pdf')
		link.symlink_to(homework)
		self.refused(moodle.upload, str(link))
		self.assertIn(f'file:    {homework.resolve()}\n  name:    link.pdf', self.approve('no'))
		self.assertEqual(FakeMoodle.seen, [])

	def test_allow_duration_expiry_and_off(self):
		homework = Path(self.dir.name) / 'report.pdf'
		homework.write_bytes(b'%PDF report')
		self.assertIn('Approval required', self.allow(tty=False))
		self.assertIn('Approval required', self.allow('status', tty=False))
		self.refused(moodle.upload, str(homework))
		shown = self.allow('30m')
		self.assertIn('allowed for 30m', shown)
		self.assertEqual(moodle.allowance_file().stat().st_mode & 0o777, 0o600)
		# Covered waiting ticket was cleared; repeated upload and writes run freely.
		self.assertEqual(list(moodle.APPROVALS.glob('*.json')), [])
		self.assertEqual(moodle.upload(str(homework))[0]['itemid'], 555)
		self.assertEqual(moodle.call('mod_assign_save_submission', {'assignmentid': 4}, write=True), [])
		self.assertEqual(moodle.call('mod_assign_submit_for_grading', {'assignmentid': 4}, write=True), [])
		self.assertEqual(len(FakeMoodle.seen), 3)
		self.assertIn('allowed for ', self.allow('status', tty=False))
		# Expired window unlinks itself and re-enables approval.
		record = json.loads(moodle.allowance_file().read_text())
		moodle.allowance_file().write_text(
			json.dumps({**record, 'granted': time.time() - 60, 'until': time.time() - 1})
		)
		self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)
		self.assertFalse(moodle.allowance_file().exists())
		# `allow off` works without a terminal and immediately revokes.
		self.allow('1h')
		self.assertIn('Approval required', self.allow('off', tty=False))
		self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)

	def test_allow_always_calls_only_and_until(self):
		homework = Path(self.dir.name) / 'report.pdf'
		homework.write_bytes(b'%PDF report')
		# Always: runs repeatedly, omits approval text from tools/list, still blocks BLOCKED functions.
		self.assertIn('allowed always', self.allow('always'))
		tools = {t['name']: t['description'] for t in moodle.tools_list()}
		self.assertNotIn('moodle-mcp approve', tools['moodle_write'])
		self.assertNotIn("user's approval", tools['moodle_upload'])
		self.assertEqual(moodle.upload(str(homework))[0]['itemid'], 555)
		self.assertEqual(moodle.call('mod_assign_submit_for_grading', {'assignmentid': 4}, write=True), [])
		with self.assertRaisesRegex(ValueError, 'blocked'):
			moodle.call('tool_mobile_call_external_functions', {}, write=True)
		self.allow('off', tty=False)
		# --calls limits total matching calls and leaves non-matching calls untouched.
		self.assertIn('2 calls left', self.allow('--calls', '2', '--only', 'moodle_upload,mod_assign_*'))
		self.refused(moodle.call, 'mod_forum_add_discussion_post', {'postid': 1}, True)
		self.assertIn('2 calls left', self.allow('status', tty=False))
		self.assertEqual(moodle.upload(str(homework))[0]['itemid'], 555)
		self.assertIn('1 call left', self.allow('status', tty=False))
		self.assertEqual(moodle.call('mod_assign_save_submission', {'assignmentid': 4}, write=True), [])
		self.assertFalse(moodle.allowance_file().exists())
		self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)
		# `allow until` accepts two-token date + time.
		import datetime as dt

		future = dt.datetime.now().astimezone() + dt.timedelta(hours=3)
		shown = self.allow('until', future.strftime('%Y-%m-%d'), future.strftime('%H:%M'), '--only=mod_assign_*')
		self.assertIn('only: mod_assign_*', shown)
		self.assertEqual(moodle.call('mod_assign_save_submission', {'assignmentid': 4}, write=True), [])
		self.refused(moodle.upload, str(homework))

	def test_allow_validation_terminal_and_corrupt_file(self):
		for bad in (
			['0m'],
			['9999999w'],
			['always', '--calls', '2'],
			['--calls', '0'],
			['--calls', 'abc'],
			['--only', 'mod_assign_*'],
			['--only', ' '],
			['off', '--calls', '1'],
			['30m', '1h'],
			['until'],
			['--nope'],
		):
			with self.assertRaises(ValueError, msg=bad):
				self.allow(*bad)
		with self.assertRaisesRegex(ValueError, 'needs a terminal'):
			self.allow('30m', tty=False)
		with self.assertRaisesRegex(ValueError, 'needs a terminal'):
			self.allow('always', tty=False)
		self.assertFalse(moodle.allowance_file().exists())
		# Malformed or tampered allow.json fails closed.
		now = time.time()
		moodle.allowance_file().parent.mkdir(parents=True, exist_ok=True)
		for bad_json in (
			'not json',
			'[]',
			json.dumps({'granted': now}),
			json.dumps({'always': False, 'granted': now, 'until': None, 'remaining': None, 'only': None}),
			json.dumps({'always': True, 'granted': now, 'until': now + 60, 'remaining': None, 'only': None}),
			json.dumps({'always': False, 'granted': now, 'until': None, 'remaining': True, 'only': None}),
			json.dumps({'always': False, 'granted': now, 'until': None, 'remaining': 0, 'only': None}),
			json.dumps({'always': True, 'granted': now, 'until': None, 'remaining': None, 'only': []}),
			json.dumps({'always': False, 'granted': now + 100, 'until': now + 50, 'remaining': None, 'only': None}),
		):
			moodle.allowance_file().write_text(bad_json)
			self.assertIsNone(moodle.read_allowance(), msg=bad_json)
			self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)

	def test_approve_can_grant_duration_or_always(self):
		homework = Path(self.dir.name) / 'report.pdf'
		homework.write_bytes(b'%PDF report')
		self.refused(moodle.upload, str(homework))
		self.refused(moodle.call, 'mod_assign_save_submission', {'assignmentid': 4}, True)
		shown = self.approve('30m')
		self.assertEqual(self.asked, 1)  # broke out once the window was granted
		self.assertIn('allowed for 30m', shown)
		self.assertEqual(list(moodle.APPROVALS.glob('*.json')), [])
		self.assertEqual(moodle.upload(str(homework))[0]['itemid'], 555)
		self.assertEqual(moodle.call('mod_assign_save_submission', {'assignmentid': 4}, write=True), [])
		self.allow('off', tty=False)
		self.refused(moodle.call, 'mod_assign_submit_for_grading', {'assignmentid': 4}, True)
		self.assertIn('allowed always', self.approve('always'))
		self.assertEqual(moodle.call('mod_assign_submit_for_grading', {'assignmentid': 4}, write=True), [])
		self.assertEqual(moodle.call('mod_assign_submit_for_grading', {'assignmentid': 4}, write=True), [])

	def test_download(self):
		url = f'{self.site}/pluginfile.php/7/mod_resource/content/1/wyk%C5%82ad.pdf?forcedownload=1'
		target = moodle.download(url)
		self.assertEqual((target.parent.parent, target.name), (moodle.CACHE, 'wykład.pdf'))
		self.assertEqual(target.read_bytes(), b'%PDF-1.7 lecture')
		self.assertEqual(FakeMoodle.seen[0][1], [('token', TOKEN)])
		self.assertEqual(moodle.download(url), target)
		mine = Path(self.dir.name) / 'mine'
		mine.mkdir()
		other = mine / 'wykład.pdf.part'  # a browser's unfinished download, say
		other.write_text('not ours')
		self.assertEqual(moodle.download(url, str(mine)), mine / 'wykład.pdf')
		self.assertEqual(other.read_text(), 'not ours')
		with self.assertRaisesRegex(ValueError, 'already exists'):
			moodle.download(url, str(mine))
		with self.assertRaisesRegex(ValueError, 'refused the file'):
			moodle.download(f'{self.site}/pluginfile.php/9/gone.pdf')
		with mock.patch.object(moodle, 'MAX_DOWNLOAD', 3), self.assertRaisesRegex(ValueError, 'larger than'):
			moodle.download(f'{self.site}/pluginfile.php/8/mod_assign/introattachment/0/lab.ipynb')
		self.assertEqual([p.name for p in moodle.CACHE.glob('*/*')], ['wykład.pdf'])
		notebook = moodle.download(f'{self.site}/pluginfile.php/8/mod_assign/introattachment/0/lab.ipynb', str(mine))
		self.assertEqual(json.loads(notebook.read_text()), {'cells': [], 'nbformat': 4})

	def test_token_never_leaves_the_site(self):
		before = len(FakeMoodle.seen)
		for url in (
			'https://evil.test/pluginfile.php/1/a.pdf',
			f'{self.site}.evil.test/pluginfile.php/1/a.pdf',
			f'{self.site}@evil.test/pluginfile.php/1/a.pdf',
			f'{self.site}/login/index.php',
			'file:///etc/passwd',
		):
			with self.assertRaisesRegex(ValueError, 'Only', msg=url):
				moodle.download(url)
		self.assertEqual(len(FakeMoodle.seen), before)


class Login(Base):
	def setUp(self):
		super().setUp()
		moodle.CONFIG.unlink()
		quiet = contextlib.redirect_stdout(io.StringIO())
		quiet.__enter__()
		self.addCleanup(quiet.__exit__, None, None, None)

	def test_password(self):
		FakeMoodle.config = {'typeoflogin': 1}
		with mock.patch('builtins.input', return_value='student'), mock.patch('getpass.getpass', return_value='secret'):
			moodle.login(f'{self.site}/')
		self.assertEqual(moodle.signed_in(), (self.site, TOKEN))
		with (
			mock.patch('builtins.input', return_value='student'),
			mock.patch('getpass.getpass', return_value='wrong'),
			self.assertRaisesRegex(ValueError, 'Invalid login'),
		):
			moodle.login(self.site)

	def test_browser(self):
		FakeMoodle.config = {'typeoflogin': 1, 'identityproviders': [{'name': 'Microsoft'}]}
		read_end, write_end = os.pipe()
		os.write(write_end, f'{sign_in_link(self.site, "p4ss")}\n'.encode())
		os.close(write_end)
		with (
			os.fdopen(read_end) as stdin,
			mock.patch.object(sys, 'stdin', stdin),
			mock.patch.dict(os.environ, {'DISPLAY': ':0'}),
			mock.patch('secrets.token_hex', return_value='p4ss'),
			mock.patch('webbrowser.open') as browser,
		):
			moodle.login(self.site)
		self.assertEqual(moodle.signed_in(), (self.site, TOKEN))
		self.assertRegex(browser.call_args[0][0], rf'^{self.site}/admin/tool/mobile/launch\.php\?.*passport=p4ss')

	def test_not_a_moodle_site(self):
		with self.assertRaisesRegex(ValueError, 'does not look like a Moodle site'):
			moodle.login(f'{self.site}/nothing')
		FakeMoodle.config = None
		with self.assertRaisesRegex(ValueError, 'does not allow the Moodle app'):
			moodle.login(self.site)
		self.assertFalse(moodle.CONFIG.exists())


class Protocol(unittest.TestCase):
	def test_stdio(self):
		lines = [
			{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}},
			{'jsonrpc': '2.0', 'method': 'notifications/initialized'},
			{'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
			{
				'jsonrpc': '2.0',
				'id': 3,
				'method': 'tools/call',
				'params': {'name': 'moodle_read', 'arguments': {'function': 'mod_quiz_start_attempt'}},
			},
			{'jsonrpc': '2.0', 'id': 4, 'method': 'resources/list'},
			{'jsonrpc': '2.0', 'id': 5, 'method': 'ping'},
		]
		text = '\n'.join(json.dumps(line) for line in lines) + '\n\nnot json\n'
		with tempfile.TemporaryDirectory() as home:
			env = {**os.environ, 'XDG_CONFIG_HOME': home, 'XDG_CACHE_HOME': home, 'XDG_STATE_HOME': home}
			run = subprocess.run(
				[sys.executable, str(SCRIPT)],
				input=text,
				capture_output=True,
				text=True,
				timeout=30,
				check=True,
				env=env,
			)
		replies = [json.loads(line) for line in run.stdout.splitlines()]
		self.assertEqual([r['id'] for r in replies], [1, 2, 3, 4, 5])
		self.assertEqual(replies[0]['result']['protocolVersion'], '2025-03-26')
		names = [t['name'] for t in replies[1]['result']['tools']]
		self.assertEqual(names, ['moodle_read', 'moodle_write', 'moodle_upload', 'moodle_download'])
		self.assertTrue(replies[2]['result']['isError'])
		self.assertIn('use moodle_write', replies[2]['result']['content'][0]['text'])
		self.assertEqual(replies[3]['error']['code'], -32601)
		self.assertEqual(replies[4]['result'], {})
		self.assertEqual(run.stderr, '')
		usage = subprocess.run(
			[sys.executable, str(SCRIPT), '--help'], capture_output=True, text=True, timeout=30, check=False
		)
		self.assertEqual((usage.returncode, usage.stdout), (1, ''))
		self.assertIn('moodle-mcp login <site>', usage.stderr)


class Approval(Base):
	def test_agent_cannot_upload_until_approved_in_a_terminal(self):
		home = Path(self.dir.name)
		moodle.CONFIG = home / 'config' / 'moodle-mcp' / 'login.json'
		moodle.save(self.site, TOKEN)
		env = {
			**os.environ,
			'HOME': str(home),
			'XDG_CONFIG_HOME': str(home / 'config'),
			'XDG_CACHE_HOME': str(home / 'cache'),
			'XDG_STATE_HOME': str(home / 'state'),
		}
		homework = home / 'report.pdf'
		homework.write_bytes(b'%PDF report')
		server = subprocess.Popen(
			[sys.executable, str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
		)
		self.addCleanup(server.stdout.close)
		self.addCleanup(server.wait, 30)
		self.addCleanup(server.stdin.close)
		calls = iter(range(1, 100))

		def tool(name, arguments):
			request = {'jsonrpc': '2.0', 'id': next(calls), 'method': 'tools/call'}
			server.stdin.write(json.dumps({**request, 'params': {'name': name, 'arguments': arguments}}) + '\n')
			server.stdin.flush()
			result = json.loads(server.stdout.readline())['result']
			return result.get('isError', False), result['content'][0]['text']

		def uploads():
			return sum(path == '/webservice/upload.php' for path, _ in FakeMoodle.seen)

		upload = {'path': str(homework), 'confirm': True, 'approved': True}
		failed, text = tool('moodle_upload', upload)
		self.assertTrue(failed)
		self.assertIn('run `moodle-mcp approve` in a terminal', text)
		approve = [sys.executable, str(SCRIPT), 'approve']
		piped = subprocess.run(approve, input='yes\n', capture_output=True, text=True, env=env, timeout=30, check=False)
		self.assertEqual(piped.returncode, 1)
		self.assertIn('needs a terminal', piped.stderr)
		self.assertTrue(tool('moodle_upload', upload)[0])
		self.assertEqual(uploads(), 0)
		code, shown = in_terminal(approve, env, b'yes\n')
		self.assertEqual(code, 0)
		self.assertIn(f'Upload a file to {self.site}', shown)
		self.assertIn('Approved', shown)
		failed, text = tool('moodle_upload', upload)
		self.assertFalse(failed, text)
		self.assertEqual(json.loads(text)[0]['itemid'], 555)
		self.assertEqual(uploads(), 1)
		self.assertTrue(tool('moodle_upload', upload)[0])
		save = {'assignmentid': 4, 'plugindata': {'files_filemanager': 555}}
		failed, text = tool('moodle_write', {'function': 'mod_assign_save_submission', 'args': save, 'confirm': True})
		self.assertTrue(failed)
		self.assertIn('moodle-mcp approve', text)
		self.assertEqual(len(FakeMoodle.seen), 1)
		# Non-TTY `allow` is rejected; TTY `allow 30m` unblocks the already-running server immediately.
		allow_cmd = [sys.executable, str(SCRIPT), 'allow']
		piped_allow = subprocess.run(
			[*allow_cmd, 'always'], capture_output=True, text=True, env=env, timeout=30, check=False
		)
		self.assertEqual(piped_allow.returncode, 1)
		self.assertIn('needs a terminal', piped_allow.stderr)
		code, shown = in_terminal([*allow_cmd, '30m'], env, b'')
		self.assertEqual(code, 0)
		self.assertIn('allowed for 30m', shown)
		failed, text = tool('moodle_write', {'function': 'mod_assign_save_submission', 'args': save})
		self.assertFalse(failed, text)
		failed, text = tool('moodle_upload', upload)
		self.assertFalse(failed, text)
		# `allow off` works without a TTY and locks the running server back down.
		off = subprocess.run([*allow_cmd, 'off'], capture_output=True, text=True, env=env, timeout=30, check=True)
		self.assertIn('Approval required', off.stdout)
		self.assertTrue(tool('moodle_upload', upload)[0])

	def test_no_approval_flag(self):
		home = Path(self.dir.name)
		moodle.CONFIG = home / 'config' / 'moodle-mcp' / 'login.json'
		moodle.save(self.site, TOKEN)
		env = {
			**os.environ,
			'HOME': str(home),
			'XDG_CONFIG_HOME': str(home / 'config'),
			'XDG_CACHE_HOME': str(home / 'cache'),
			'XDG_STATE_HOME': str(home / 'state'),
		}
		homework = home / 'report.pdf'
		homework.write_bytes(b'%PDF report')
		lines = [
			{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
			{
				'jsonrpc': '2.0',
				'id': 2,
				'method': 'tools/call',
				'params': {'name': 'moodle_upload', 'arguments': {'path': str(homework)}},
			},
			{
				'jsonrpc': '2.0',
				'id': 3,
				'method': 'tools/call',
				'params': {
					'name': 'moodle_write',
					'arguments': {'function': 'mod_assign_submit_for_grading', 'args': {'assignmentid': 4}},
				},
			},
			{
				'jsonrpc': '2.0',
				'id': 4,
				'method': 'tools/call',
				'params': {'name': 'moodle_write', 'arguments': {'function': 'tool_mobile_call_external_functions'}},
			},
		]
		run = subprocess.run(
			[sys.executable, str(SCRIPT), '--no-approval'],
			input='\n'.join(json.dumps(line) for line in lines) + '\n',
			capture_output=True,
			text=True,
			timeout=30,
			check=True,
			env=env,
		)
		replies = [json.loads(line)['result'] for line in run.stdout.splitlines()]
		tools = {t['name']: t['description'] for t in replies[0]['tools']}
		self.assertNotIn('moodle-mcp approve', tools['moodle_write'])
		self.assertFalse(replies[1].get('isError', False), replies[1])
		self.assertEqual(json.loads(replies[1]['content'][0]['text'])[0]['itemid'], 555)
		self.assertFalse(replies[2].get('isError', False), replies[2])
		self.assertTrue(replies[3]['isError'])
		self.assertIn('blocked', replies[3]['content'][0]['text'])
		# Running `--no-approval` on a terminal prints usage instead of hanging.
		code, shown = in_terminal([sys.executable, str(SCRIPT), '--no-approval'], env, b'')
		self.assertEqual(code, 1)
		self.assertIn('moodle-mcp [--no-approval]', shown)


def in_terminal(command, env, typed):
	"""Runs command on a pseudo-terminal, types `typed` at its prompt; returns its exit code and output."""
	main, sub = pty.openpty()
	process = subprocess.Popen(command, stdin=sub, stdout=sub, stderr=sub, env=env, start_new_session=True)
	os.close(sub)
	out, deadline = b'', time.monotonic() + 30
	while time.monotonic() < deadline:
		if not select.select([main], [], [], 0.5)[0]:
			if process.poll() is not None:
				break
			continue
		try:
			chunk = os.read(main, 4096)
		except OSError:
			break  # the program ended and closed the terminal
		out += chunk
		if b'Type yes' in out and typed:
			os.write(main, typed)
			typed = b''
	os.close(main)
	return process.wait(30), out.decode()


if __name__ == '__main__':
	unittest.main()
