import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

import 'pairing.dart';

/// A refusal or failure from Lock & Land, with the text it gave (already in the app's language).
class ApiException implements Exception {
  ApiException(this.message, {this.status = 0});
  final String message;
  final int status;
  @override
  String toString() => message;
}

/// Everything the phone asks of Lock & Land. The real one talks to the desktop ([LinkApi]); [DemoApi] has
/// invented jobs for trying the app without a computer and for tests. When the planned /v1 API exists, a
/// third implementation plugs in here and the screens stay the same.
abstract class LockAndLandApi {
  String get label;
  Future<Map<String, dynamic>> hello();
  Future<Map<String, dynamic>> queue({int? open});
  Future<Map<String, dynamic>> card(int id);
  Future<Map<String, dynamic>> tracker();

  /// Web hand-off: answers {open, copy, done}, or {confirm, override: true} when the letter has red problems.
  Future<Map<String, dynamic>> approve(int id, {bool override = false});
  Future<Map<String, dynamic>> reject(int id, String reason);
  Future<Map<String, dynamic>> redraft(int id);
  Future<Map<String, dynamic>> submitted(int id);
  Future<Map<String, dynamic>> stage(int id, String stage);

  /// Every job, filtered: {jobs, more}. [list] is one of [searchLists].
  Future<Map<String, dynamic>> search({String text = '', String list = 'any', int? minScore, int limit = 25});

  /// One job of any list: list fields plus fit, letter_draft, ad_text_untrusted, history.
  Future<Map<String, dynamic>> job(int id);

  /// A job you found yourself. The computer scores it and writes its letter; it then shows up under Review.
  Future<Map<String, dynamic>> addJob(
      {required String title, required String text, String company = '', String location = '', String url = ''});
}

const searchLists = ['any', 'new', 'scored', 'letter_ready', 'apply_now', 'applied', 'filtered_out', 'skipped', 'error'];

/// The phone link to Lock & Land on the computer: HTTPS to the addresses in the pairing code, trusting only the
/// certificate whose SHA-256 is in that code, with the code's token on every request.
class LinkApi implements LockAndLandApi {
  LinkApi(this.pairing, {this.extraHosts = const []}) {
    // No trusted roots at all: every certificate goes through the fingerprint check below.
    _client = HttpClient(context: SecurityContext(withTrustedRoots: false))
      ..connectionTimeout = const Duration(seconds: 4)
      ..idleTimeout = const Duration(seconds: 15)
      ..badCertificateCallback = (cert, host, port) => pinMatches(cert.der, pairing.fingerprint);
  }

  final Pairing pairing;
  final List<String> extraHosts;
  late final HttpClient _client;
  String? _host;

  static bool pinMatches(List<int> der, String fingerprint) =>
      sha256.convert(der).toString() == fingerprint.toLowerCase();

  @override
  String get label => _host == null ? pairing.name : '${pairing.name} ($_host)';

  Future<String> _findHost() async {
    if (_host != null) return _host!;
    Object? last;
    for (final h in pairing.candidates(extra: extraHosts)) {
      try {
        await _send(h, 'GET', '/api/phone/hello', timeout: const Duration(seconds: 4));
        return _host = h;
      } on ApiException catch (e) {
        if (e.status == 401 || e.status == 429) rethrow; // reached it: the code is wrong or locked
        last = e;
      } catch (e) {
        last = e;
      }
    }
    throw ApiException(
        'Could not reach ${pairing.name}. Is Lock & Land running there with the phone link on, and is this phone '
        'on the same Wi-Fi or VPN?${last == null ? '' : ' ($last)'}');
  }

  Future<Map<String, dynamic>> _send(String host, String method, String path,
      {Map<String, Object?>? body, Duration timeout = const Duration(seconds: 60)}) async {
    final uri = Uri(scheme: 'https', host: host, port: pairing.port, path: path.split('?').first,
        query: path.contains('?') ? path.split('?').last : null);
    final req = await _client.openUrl(method, uri).timeout(timeout);
    req.headers.set(HttpHeaders.authorizationHeader, 'Bearer ${pairing.token}');
    req.headers.contentType = ContentType.json;
    if (body != null) req.add(utf8.encode(jsonEncode(body)));
    final res = await req.close().timeout(timeout);
    final text = await res.transform(utf8.decoder).join().timeout(timeout);
    Object? data;
    try {
      data = text.isEmpty ? null : jsonDecode(text);
    } catch (_) {
      data = null;
    }
    if (res.statusCode >= 400) {
      final detail = data is Map && data['detail'] is String ? data['detail'] as String : 'Error ${res.statusCode}';
      throw ApiException(detail, status: res.statusCode);
    }
    return data is Map<String, dynamic> ? data : <String, dynamic>{};
  }

  Future<Map<String, dynamic>> _call(String method, String path, [Map<String, Object?>? body]) async {
    final host = await _findHost();
    try {
      return await _send(host, method, path, body: body);
    } on SocketException {
      _host = null; // the computer moved network or went to sleep: look again next time
      rethrow;
    } on TimeoutException {
      _host = null;
      rethrow;
    }
  }

  @override
  Future<Map<String, dynamic>> hello() => _call('GET', '/api/phone/hello');
  @override
  Future<Map<String, dynamic>> queue({int? open}) => _call('GET', open == null ? '/api/queue' : '/api/queue?open=$open');
  @override
  Future<Map<String, dynamic>> card(int id) => _call('GET', '/api/jobs/$id/card');
  @override
  Future<Map<String, dynamic>> tracker() => _call('GET', '/api/tracker');
  @override
  Future<Map<String, dynamic>> approve(int id, {bool override = false}) =>
      _call('POST', '/api/jobs/$id/approve', {'override': override});
  @override
  Future<Map<String, dynamic>> reject(int id, String reason) => _call('POST', '/api/jobs/$id/reject', {'reason': reason});
  @override
  Future<Map<String, dynamic>> redraft(int id) => _call('POST', '/api/jobs/$id/redraft', {});
  @override
  Future<Map<String, dynamic>> submitted(int id) => _call('POST', '/api/jobs/$id/submitted', {});
  @override
  Future<Map<String, dynamic>> stage(int id, String stage) => _call('POST', '/api/jobs/$id/stage', {'stage': stage});
  @override
  Future<Map<String, dynamic>> search({String text = '', String list = 'any', int? minScore, int limit = 25}) =>
      _call('POST', '/api/phone/search',
          {if (text.trim().isNotEmpty) 'text': text.trim(), 'stage': list, 'min_score': ?minScore, 'limit': limit});
  @override
  Future<Map<String, dynamic>> job(int id) => _call('GET', '/api/phone/jobs/$id');
  @override
  Future<Map<String, dynamic>> addJob(
          {required String title, required String text, String company = '', String location = '', String url = ''}) =>
      _call('POST', '/api/jobs/add', {
        'title': title.trim(),
        'text': text.trim(),
        if (company.trim().isNotEmpty) 'company': company.trim(),
        if (location.trim().isNotEmpty) 'location': location.trim(),
        if (url.trim().isNotEmpty) 'url': url.trim(),
      });
}

/// Invented jobs, kept in memory only: try the app with no computer, and the widget tests.
class DemoApi implements LockAndLandApi {
  DemoApi() {
    _jobs.addAll([
      _job(1, 'IT Systems Administrator', 'Example Robotics', 'Barcelona (hybrid)', 86, 'needs_review', 'manual'),
      _job(2, 'Endpoint Engineer (Intune)', 'Sample Health', 'Remote, EU', 81, 'needs_review', 'manual'),
      _job(3, 'IT Lead', 'Demo Logistics', 'Madrid', 74, 'needs_review', 'email'),
      _job(4, 'Identity Engineer (Okta)', 'Placeholder Bank', 'Remote, Spain', 79, 'awaiting_click', 'manual'),
      _job(5, 'Service Desk Lead', 'Fictional Retail', 'Barcelona', 70, 'submitted', 'manual')..['track'] = 'interview',
    ]);
  }

  final List<Map<String, dynamic>> _jobs = [];
  int _next = 100;
  static const _list = {
    'needs_review': 'letter_ready', 'awaiting_click': 'apply_now', 'submitted': 'applied', 'rejected': 'skipped',
    'scored': 'scored',
  };
  static const stages = ['applied', 'interview', 'offer', 'rejected', 'withdrawn'];

  static Map<String, dynamic> _job(int id, String title, String company, String loc, int score, String state, String route) => {
        'id': id, 'title': title, 'company': company, 'location': loc, 'score': score, 'state': state,
        'route': route, 'url': 'https://example.com/jobs/$id',
        'letter': 'Dear hiring team,\n\nThis is an invented letter for the demo. In the real app the letter '
            'Lock & Land wrote on your computer appears here, built only from facts in your CV.\n\nKind regards',
        'reasons': ['Matches Intune, Okta and endpoint security', 'Hybrid in your city'],
        'red_flags': ['Salary not stated'], 'gaps': ['No Jamf experience listed'],
        'validation': {'hard': [], 'soft': []}, 'answers': [], 'track': 'applied', 'stage': 'applied',
        'changed': '2026-12-01',
      };

  Map<String, dynamic> _find(int id) =>
      _jobs.firstWhere((j) => j['id'] == id, orElse: () => throw ApiException('No such job', status: 404));

  @override
  String get label => 'Demo';
  @override
  Future<Map<String, dynamic>> hello() async => {'app': 'lockandland', 'version': 'demo', 'lang': 'en'};
  @override
  Future<Map<String, dynamic>> queue({int? open}) async => {
        'review': _jobs.where((j) => j['state'] == 'needs_review').toList(),
        'waiting': _jobs.where((j) => ['awaiting_click', 'approved', 'needs_human'].contains(j['state'])).toList(),
        'reasons': ['wrong role', 'location', 'salary or level', 'company', 'other'],
        'reason_labels': ['wrong role', 'location', 'salary or level', 'company', 'other'],
        'workers_alive': true,
      };
  @override
  Future<Map<String, dynamic>> card(int id) async => _find(id);
  @override
  Future<Map<String, dynamic>> tracker() async {
    final jobs = _jobs.where((j) => j['state'] == 'submitted').toList();
    return {'jobs': jobs, 'stages': stages};
  }

  @override
  Future<Map<String, dynamic>> approve(int id, {bool override = false}) async {
    final j = _find(id);
    if (j['route'] == 'email') {
      throw ApiException('Email applications are sent from the computer. Approve this one there.', status: 409);
    }
    j['state'] = 'awaiting_click';
    return {'open': j['url'], 'copy': j['letter'], 'done': 'Letter copied. Apply in your own browser, then press I applied.'};
  }

  @override
  Future<Map<String, dynamic>> reject(int id, String reason) async {
    _find(id)['state'] = 'rejected';
    return {'done': 'Rejected ($reason).'};
  }

  @override
  Future<Map<String, dynamic>> redraft(int id) async => {'done': 'Redraft queued: the new letter appears here in about a minute.'};
  @override
  Future<Map<String, dynamic>> submitted(int id) async {
    _find(id)['state'] = 'submitted';
    return {'done': "Marked as applied. It's in the Tracker now."};
  }

  @override
  Future<Map<String, dynamic>> search({String text = '', String list = 'any', int? minScore, int limit = 25}) async {
    final words = text.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty);
    final hits = _jobs.where((j) {
      final l = _list[j['state']] ?? j['state'];
      final hay = '${j['title']} ${j['company']}'.toLowerCase();
      return (list == 'any' || l == list) &&
          (minScore == null || ((j['score'] as int?) ?? -1) >= minScore) &&
          words.every(hay.contains);
    }).map((j) => {...j, 'list': _list[j['state']] ?? j['state']}).toList();
    return {'jobs': hits.take(limit).toList(), 'more': hits.length > limit};
  }

  @override
  Future<Map<String, dynamic>> job(int id) async {
    final j = _find(id);
    return {
      ...j,
      'list': _list[j['state']] ?? j['state'],
      'fit': {'reasons': j['reasons'], 'red_flags': j['red_flags'], 'gaps': j['gaps']},
      'letter_draft': j['letter'],
      'ad_text_untrusted': 'An invented job ad for the demo.',
      'history': [
        {'at': '2026-12-01T09:00:00', 'from': 'new', 'to': 'scored', 'by': 'app', 'why': 'scored'},
      ],
    };
  }

  @override
  Future<Map<String, dynamic>> addJob(
      {required String title, required String text, String company = '', String location = '', String url = ''}) async {
    if (title.trim().isEmpty) throw ApiException('Give the job title.', status: 400);
    if (text.trim().length < 150) {
      throw ApiException('Paste the whole ad text (it looks too short to tailor a CV to).', status: 400);
    }
    final j = _job(_next++, title.trim(), company.trim(), location.trim(), 0, 'scored', 'manual')..['score'] = null;
    _jobs.add(j);
    return {'id': j['id'], 'done': 'Added. Lock & Land scores it and writes a letter; it shows up under Review.'};
  }

  @override
  Future<Map<String, dynamic>> stage(int id, String stage) async {
    if (!stages.contains(stage)) throw ApiException('Unknown stage', status: 400);
    final j = _find(id);
    j['track'] = stage;
    j['stage'] = stage;
    return {'done': 'Stage set to $stage.'};
  }
}
