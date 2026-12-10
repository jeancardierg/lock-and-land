import 'dart:convert';

/// What the desktop's pairing code (QR or text) holds: `LL1:` + base64url JSON
/// {v: 1, h: [addresses], p: port, t: token, f: sha256 of the certificate, n: computer name}.
class Pairing {
  Pairing({
    required this.hosts,
    required this.port,
    required this.token,
    required this.fingerprint,
    required this.name,
  });

  final List<String> hosts;
  final int port;
  final String token;
  final String fingerprint; // lowercase hex, 64 characters
  final String name;

  static const prefix = 'LL1:';

  /// Reads a pairing code. Throws [FormatException] with a short reason when it is not one.
  static Pairing parse(String input) {
    final code = input.trim();
    if (!code.startsWith(prefix)) {
      throw const FormatException('not a Lock & Land pairing code');
    }
    var raw = code.substring(prefix.length).replaceAll(RegExp(r'\s'), '');
    raw = raw.padRight(raw.length + (4 - raw.length % 4) % 4, '=');
    final Object? data;
    try {
      data = jsonDecode(utf8.decode(base64Url.decode(raw)));
    } catch (_) {
      throw const FormatException('the code is damaged');
    }
    if (data is! Map || data['v'] != 1) {
      throw const FormatException('this code is for another version of the app');
    }
    final hosts = (data['h'] is List ? data['h'] as List : const [])
        .whereType<String>()
        .where(_isAddress)
        .take(8)
        .toList();
    final port = data['p'];
    final token = data['t'];
    final fp = data['f'];
    if (port is! int || port < 1 || port > 65535) {
      throw const FormatException('the code has no valid port');
    }
    if (token is! String || token.length < 20) {
      throw const FormatException('the code has no valid token');
    }
    if (fp is! String || !RegExp(r'^[0-9a-f]{64}$').hasMatch(fp)) {
      throw const FormatException('the code has no valid fingerprint');
    }
    final name = data['n'] is String ? (data['n'] as String) : 'computer';
    return Pairing(
      hosts: hosts,
      port: port,
      token: token,
      fingerprint: fp,
      name: name.length > 40 ? name.substring(0, 40) : name,
    );
  }

  /// IPv4 addresses or simple host names only: nothing that could smuggle a path or a user into the URL.
  static bool _isAddress(String h) =>
      RegExp(r'^(\d{1,3}\.){3}\d{1,3}$').hasMatch(h) ||
      RegExp(r'^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$').hasMatch(h);

  Map<String, Object> toJson() =>
      {'v': 1, 'h': hosts, 'p': port, 't': token, 'f': fingerprint, 'n': name};

  String encode() =>
      prefix + base64Url.encode(utf8.encode(jsonEncode(toJson()))).replaceAll('=', '');

  /// The addresses to try, in order. [extra] adds e.g. 10.0.2.2, which is the computer as seen from the
  /// Android emulator, and a manual address the person typed.
  List<String> candidates({List<String> extra = const []}) =>
      [...hosts, ...extra.where((e) => !hosts.contains(e))];
}
