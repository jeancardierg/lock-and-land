import 'dart:io' show Platform;

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:url_launcher/url_launcher.dart';

import 'api.dart';
import 'pairing.dart';
import 'strings.dart';

const brand = Color(0xFFF26B1D); // Lock & Land orange

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const LockAndLandApp());
}

/// Only the pairing code is stored (Keychain on iOS, Keystore-backed on Android). Job data is never written to
/// the phone: it lives in memory while the app is open.
class Store {
  static const _s = FlutterSecureStorage();
  static Future<(Pairing?, String)> load() async {
    try {
      final code = await _s.read(key: 'pairing');
      final extra = await _s.read(key: 'host') ?? '';
      return (code == null ? null : Pairing.parse(code), extra);
    } catch (_) {
      return (null, '');
    }
  }

  static Future<void> save(Pairing p, String host) async {
    await _s.write(key: 'pairing', value: p.encode());
    await _s.write(key: 'host', value: host);
  }

  static Future<void> clear() async {
    await _s.delete(key: 'pairing');
    await _s.delete(key: 'host');
  }
}

List<String> extraHosts(String manual) => [
      if (manual.trim().isNotEmpty) manual.trim(),
      if (Platform.isAndroid) '10.0.2.2', // the computer, seen from the Android emulator
    ];

class LockAndLandApp extends StatefulWidget {
  const LockAndLandApp({super.key, this.api});
  final LockAndLandApi? api; // tests pass a DemoApi
  @override
  State<LockAndLandApp> createState() => _AppState();
}

class _AppState extends State<LockAndLandApp> {
  LockAndLandApi? api;
  bool loading = true;

  @override
  void initState() {
    super.initState();
    if (widget.api != null) {
      api = widget.api;
      loading = false;
    } else {
      Store.load().then((v) => setState(() {
            final (p, host) = v;
            api = p == null ? null : LinkApi(p, extraHosts: extraHosts(host));
            loading = false;
          }));
    }
  }

  @override
  Widget build(BuildContext context) {
    ThemeData theme(Brightness b) => ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: brand, brightness: b), useMaterial3: true);
    return MaterialApp(
      title: 'Lock & Land',
      theme: theme(Brightness.light),
      darkTheme: theme(Brightness.dark),
      home: loading
          ? const Scaffold(body: Center(child: CircularProgressIndicator()))
          : api == null
              ? PairScreen(onPaired: (a) => setState(() => api = a))
              : HomeScreen(api: api!, onUnpair: () async {
                  await Store.clear();
                  setState(() => api = null);
                }),
    );
  }
}

// ---------------- pairing ----------------

class PairScreen extends StatefulWidget {
  const PairScreen({super.key, required this.onPaired});
  final void Function(LockAndLandApi) onPaired;
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final code = TextEditingController();
  final host = TextEditingController();
  String? error;
  bool busy = false;

  Future<void> pair(String text) async {
    setState(() {
      error = null;
      busy = true;
    });
    try {
      final p = Pairing.parse(text);
      final api = LinkApi(p, extraHosts: extraHosts(host.text));
      await api.hello();
      await Store.save(p, host.text.trim());
      widget.onPaired(api);
    } on FormatException {
      setState(() => error = S.t('That is not a Lock & Land pairing code'));
    } catch (e) {
      setState(() => error = '$e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> scan() async {
    final text = await Navigator.of(context).push<String>(MaterialPageRoute(builder: (_) => const ScanScreen()));
    if (text != null) {
      code.text = text;
      await pair(text);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Lock & Land')),
        body: ListView(padding: const EdgeInsets.all(20), children: [
          Text(S.t('Pair with your computer'), style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(height: 8),
          Text(S.t('On your computer, open Lock & Land > Configuration > Phone app, turn the phone link on, then scan the code.')),
          const SizedBox(height: 20),
          FilledButton.icon(
              onPressed: busy ? null : scan, icon: const Icon(Icons.qr_code_scanner), label: Text(S.t('Scan the code'))),
          const SizedBox(height: 24),
          Text(S.t('Paste the code'), style: Theme.of(context).textTheme.titleMedium),
          TextField(
              key: const Key('code'),
              controller: code,
              maxLines: 3,
              autocorrect: false,
              enableSuggestions: false,
              decoration: InputDecoration(labelText: S.t('Pairing code'), hintText: 'LL1:...')),
          TextField(
              key: const Key('host'),
              controller: host,
              autocorrect: false,
              keyboardType: TextInputType.url,
              decoration: InputDecoration(
                  labelText: S.t('Computer address (optional)'),
                  helperText: S.t('Only if the phone cannot find the computer, e.g. 10.0.2.2 in the Android emulator.'),
                  helperMaxLines: 3)),
          const SizedBox(height: 12),
          Row(children: [
            OutlinedButton(onPressed: busy ? null : () => pair(code.text), child: Text(S.t('Pair'))),
            if (busy) const Padding(padding: EdgeInsets.only(left: 16), child: CircularProgressIndicator()),
          ]),
          if (error != null)
            Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(error!, style: TextStyle(color: Theme.of(context).colorScheme.error))),
          const Divider(height: 40),
          TextButton(onPressed: () => widget.onPaired(DemoApi()), child: Text(S.t('Try the demo'))),
          Text(S.t('Invented jobs, nothing is sent anywhere.'), style: Theme.of(context).textTheme.bodySmall),
        ]),
      );
}

class ScanScreen extends StatefulWidget {
  const ScanScreen({super.key});
  @override
  State<ScanScreen> createState() => _ScanScreenState();
}

class _ScanScreenState extends State<ScanScreen> {
  bool done = false;
  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(S.t('Point the camera at the code on your computer.'), style: const TextStyle(fontSize: 15))),
        body: MobileScanner(onDetect: (cap) {
          for (final b in cap.barcodes) {
            final v = b.rawValue;
            if (!done && v != null && v.startsWith(Pairing.prefix)) {
              done = true;
              Navigator.of(context).pop(v);
              return;
            }
          }
        }),
      );
}

// ---------------- the three lists ----------------

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.api, required this.onUnpair});
  final LockAndLandApi api;
  final VoidCallback onUnpair;
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int tab = 0;
  Map<String, dynamic>? q, tr;
  String? error;
  bool loading = false;

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    setState(() => loading = true);
    try {
      final a = await widget.api.queue();
      final b = await widget.api.tracker();
      setState(() {
        q = a;
        tr = b;
        error = null;
      });
    } catch (e) {
      setState(() => error = '$e');
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  void toast(String m) => ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  Future<void> run(Future<Map<String, dynamic>> Function() f) async {
    try {
      final r = await f();
      if (r['done'] is String) toast(r['done'] as String);
    } catch (e) {
      toast('$e');
    }
    await load();
  }

  Future<void> openJob(Map<String, dynamic> j, {required bool waiting}) async {
    await Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => JobScreen(api: widget.api, id: j['id'] as int, waiting: waiting, reasons: q?['reasons'], reasonLabels: q?['reason_labels'])));
    await load();
  }

  List<Map<String, dynamic>> _list(Map<String, dynamic>? m, String k) =>
      ((m?[k] as List?) ?? const []).whereType<Map>().map((e) => e.cast<String, dynamic>()).toList();

  Widget _jobTile(Map<String, dynamic> j, {Widget? trailing, VoidCallback? onTap}) => ListTile(
        title: Text('${j['title'] ?? ''}'),
        subtitle: Text([j['company'], j['location']].where((x) => x != null && '$x'.isNotEmpty).join(' · ')),
        leading: j['score'] == null
            ? null
            : CircleAvatar(backgroundColor: brand.withValues(alpha: .15), child: Text('${j['score']}', style: const TextStyle(fontSize: 13))),
        trailing: trailing,
        onTap: onTap,
      );

  Widget body() {
    if (tab == 3) return SearchTab(api: widget.api);
    if (error != null && q == null) {
      return Center(
          child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Text(error!, textAlign: TextAlign.center),
                const SizedBox(height: 12),
                FilledButton(onPressed: load, child: Text(S.t('Retry'))),
              ])));
    }
    if (q == null) return const Center(child: CircularProgressIndicator());
    final items = switch (tab) {
      0 => _list(q, 'review'),
      1 => _list(q, 'waiting'),
      _ => _list(tr, 'jobs'),
    };
    final empty = [S.t('Nothing to review.'), S.t('Nothing waiting for you.'), S.t('No applications yet.')][tab];
    final stages = ((tr?['stages'] as List?) ?? const []).whereType<String>().toList();
    return RefreshIndicator(
      onRefresh: load,
      child: items.isEmpty
          ? ListView(children: [Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(empty)))])
          : ListView.separated(
              itemCount: items.length,
              separatorBuilder: (_, _) => const Divider(height: 1),
              itemBuilder: (_, i) {
                final j = items[i];
                if (tab == 2) {
                  return _jobTile(j,
                      trailing: DropdownButton<String>(
                          value: stages.contains(j['track']) ? j['track'] as String : null,
                          items: [for (final s in stages) DropdownMenuItem(value: s, child: Text(S.t(s)))],
                          onChanged: (s) => s == null ? null : run(() => widget.api.stage(j['id'] as int, s))));
                }
                return _jobTile(j, onTap: () => openJob(j, waiting: tab == 1));
              }),
    );
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(
          title: const Text('Lock & Land'),
          actions: [
            if (loading) const Padding(padding: EdgeInsets.all(16), child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))),
            IconButton(tooltip: S.t('Retry'), onPressed: load, icon: const Icon(Icons.refresh)),
            PopupMenuButton<String>(
              tooltip: S.t('Settings'),
              onSelected: (v) => v == 'unpair' ? widget.onUnpair() : null,
              itemBuilder: (_) => [
                PopupMenuItem(enabled: false, child: Text('${S.t('Connected to')} ${widget.api.label}')),
                PopupMenuItem(value: 'unpair', child: Text(S.t('Unpair this phone'))),
              ],
            ),
          ],
        ),
        body: body(),
        bottomNavigationBar: NavigationBar(
          selectedIndex: tab,
          onDestinationSelected: (i) => setState(() => tab = i),
          destinations: [
            NavigationDestination(
                icon: Badge(isLabelVisible: _list(q, 'review').isNotEmpty, label: Text('${_list(q, 'review').length}'), child: const Icon(Icons.inbox)),
                label: S.t('Review')),
            NavigationDestination(icon: const Icon(Icons.hourglass_bottom), label: S.t('Waiting')),
            NavigationDestination(icon: const Icon(Icons.timeline), label: S.t('Tracker')),
            NavigationDestination(icon: const Icon(Icons.search), label: S.t('All jobs')),
          ],
        ),
        floatingActionButton: tab == 3 || tab == 0
            ? FloatingActionButton.extended(
                onPressed: () async {
                  await Navigator.of(context).push(MaterialPageRoute(builder: (_) => AddJobScreen(api: widget.api)));
                  await load();
                },
                icon: const Icon(Icons.add),
                label: Text(S.t('Add a job')))
            : null,
      );
}

// ---------------- one job ----------------

class JobScreen extends StatefulWidget {
  const JobScreen({super.key, required this.api, required this.id, required this.waiting, this.reasons, this.reasonLabels});
  final LockAndLandApi api;
  final int id;
  final bool waiting;
  final Object? reasons, reasonLabels;
  @override
  State<JobScreen> createState() => _JobScreenState();
}

class _JobScreenState extends State<JobScreen> {
  Map<String, dynamic>? c;
  String? error;

  @override
  void initState() {
    super.initState();
    widget.api.card(widget.id).then((v) => setState(() => c = v), onError: (e) => setState(() => error = '$e'));
  }

  void toast(String m) => ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  Future<void> openAd(String? url) async {
    final u = Uri.tryParse(url ?? '');
    if (u != null && (u.scheme == 'https' || u.scheme == 'http')) {
      await launchUrl(u, mode: LaunchMode.externalApplication);
    }
  }

  Future<void> apply({bool override = false}) async {
    try {
      final r = await widget.api.approve(widget.id, override: override);
      if (r['confirm'] is String && mounted) {
        final ok = await showDialog<bool>(
            context: context,
            builder: (d) => AlertDialog(content: Text(r['confirm'] as String), actions: [
                  TextButton(onPressed: () => Navigator.pop(d, false), child: Text(S.t('Cancel'))),
                  FilledButton(onPressed: () => Navigator.pop(d, true), child: Text(S.t('Approve anyway'))),
                ]));
        if (ok == true) await apply(override: true);
        return;
      }
      if (r['copy'] is String) await Clipboard.setData(ClipboardData(text: r['copy'] as String));
      toast(S.t('Letter copied. Apply in the browser, then come back and press I applied.'));
      await openAd(r['open'] as String?);
      if (mounted) Navigator.pop(context);
    } catch (e) {
      toast('$e');
    }
  }

  Future<void> skip() async {
    final keys = ((widget.reasons as List?) ?? const ['other']).whereType<String>().toList();
    final labels = ((widget.reasonLabels as List?) ?? keys).whereType<String>().toList();
    final reason = await showModalBottomSheet<String>(
        context: context,
        builder: (d) => SafeArea(
            child: ListView(shrinkWrap: true, children: [
              ListTile(title: Text(S.t('Why skip it?'), style: const TextStyle(fontWeight: FontWeight.bold))),
              for (var i = 0; i < keys.length; i++)
                ListTile(title: Text(i < labels.length ? labels[i] : keys[i]), onTap: () => Navigator.pop(d, keys[i])),
            ])));
    if (reason == null) return;
    await _do(() => widget.api.reject(widget.id, reason), close: true);
  }

  Future<void> _do(Future<Map<String, dynamic>> Function() f, {bool close = false}) async {
    try {
      final r = await f();
      if (r['done'] is String) toast(r['done'] as String);
      if (close && mounted) Navigator.pop(context);
    } catch (e) {
      toast('$e');
    }
  }

  Widget section(String title, Object? items) {
    final list = ((items as List?) ?? const []).map((e) => '$e').where((e) => e.isNotEmpty).toList();
    if (list.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(title, style: Theme.of(context).textTheme.titleSmall),
        for (final x in list) Padding(padding: const EdgeInsets.only(top: 4), child: Text('• $x')),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final j = c;
    return Scaffold(
      appBar: AppBar(title: Text(j == null ? '' : '${j['company'] ?? ''}')),
      body: j == null
          ? Center(child: error == null ? const CircularProgressIndicator() : Text(error!))
          : ListView(padding: const EdgeInsets.all(16), children: [
              Text('${j['title'] ?? ''}', style: Theme.of(context).textTheme.titleLarge),
              Text([j['company'], j['location']].where((x) => x != null && '$x'.isNotEmpty).join(' · ')),
              if (j['score'] != null) Text('${S.t('Score')}: ${j['score']}'),
              section(S.t('Why it fits'), j['reasons']),
              section(S.t('Watch out'), j['red_flags']),
              section(S.t('Gaps'), j['gaps']),
              const SizedBox(height: 16),
              Text(S.t('Letter'), style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: 4),
              SelectableText('${j['letter'] ?? ''}'),
              const SizedBox(height: 90),
            ]),
      bottomNavigationBar: j == null
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Wrap(spacing: 8, runSpacing: 8, alignment: WrapAlignment.end, children: widget.waiting
                    ? [
                        OutlinedButton(onPressed: () => openAd(j['url'] as String?), child: Text(S.t('Open the ad'))),
                        OutlinedButton(
                            onPressed: () async {
                              await Clipboard.setData(ClipboardData(text: '${j['letter'] ?? ''}'));
                              toast(S.t('Copied'));
                            },
                            child: Text(S.t('Copy the letter'))),
                        FilledButton(onPressed: () => _do(() => widget.api.submitted(widget.id), close: true), child: Text(S.t('I applied'))),
                      ]
                    : [
                        OutlinedButton(onPressed: skip, child: Text(S.t('Skip'))),
                        OutlinedButton(onPressed: () => _do(() => widget.api.redraft(widget.id), close: true), child: Text(S.t('Rewrite letter'))),
                        j['route'] == 'email'
                            ? Text(S.t('Email application: approve it on the computer.'))
                            : FilledButton(onPressed: apply, child: Text(S.t('Apply'))),
                      ]),
              ),
            ),
    );
  }
}

// ---------------- all jobs (search) ----------------

String listLabel(String l) => S.t(const {
      'any': 'Any list', 'new': 'New', 'scored': 'Scored', 'letter_ready': 'Letter ready', 'apply_now': 'Apply now',
      'applied': 'Applied', 'filtered_out': 'Filtered out', 'skipped': 'Skipped', 'error': 'Error',
    }[l] ?? l);

class SearchTab extends StatefulWidget {
  const SearchTab({super.key, required this.api});
  final LockAndLandApi api;
  @override
  State<SearchTab> createState() => _SearchTabState();
}

class _SearchTabState extends State<SearchTab> {
  final text = TextEditingController();
  String list = 'any';
  List<Map<String, dynamic>> jobs = [];
  bool more = false, busy = false;
  String? error;

  @override
  void initState() {
    super.initState();
    run();
  }

  Future<void> run() async {
    setState(() => busy = true);
    try {
      final r = await widget.api.search(text: text.text, list: list);
      setState(() {
        jobs = ((r['jobs'] as List?) ?? const []).whereType<Map>().map((e) => e.cast<String, dynamic>()).toList();
        more = r['more'] == true;
        error = null;
      });
    } catch (e) {
      setState(() => error = '$e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: Row(children: [
            Expanded(
                child: TextField(
                    key: const Key('search'),
                    controller: text,
                    textInputAction: TextInputAction.search,
                    onSubmitted: (_) => run(),
                    decoration: InputDecoration(hintText: S.t('Search title, company or ad'), prefixIcon: const Icon(Icons.search)))),
            const SizedBox(width: 8),
            DropdownButton<String>(
                value: list,
                items: [for (final l in searchLists) DropdownMenuItem(value: l, child: Text(listLabel(l)))],
                onChanged: (v) {
                  setState(() => list = v ?? 'any');
                  run();
                }),
          ]),
        ),
        if (busy) const LinearProgressIndicator(),
        if (error != null) Padding(padding: const EdgeInsets.all(16), child: Text(error!)),
        Expanded(
          child: RefreshIndicator(
            onRefresh: run,
            child: ListView(children: [
              for (final j in jobs)
                ListTile(
                  title: Text('${j['title'] ?? ''}'),
                  subtitle: Text([j['company'], j['location'], listLabel('${j['list'] ?? ''}')]
                      .where((x) => x != null && '$x'.isNotEmpty)
                      .join(' · ')),
                  leading: j['score'] == null
                      ? null
                      : CircleAvatar(
                          backgroundColor: brand.withValues(alpha: .15),
                          child: Text('${j['score']}', style: const TextStyle(fontSize: 13))),
                  onTap: () async {
                    await Navigator.of(context)
                        .push(MaterialPageRoute(builder: (_) => JobDetailScreen(api: widget.api, id: j['id'] as int)));
                    await run();
                  },
                ),
              if (jobs.isEmpty && !busy && error == null)
                Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(S.t('No jobs found.')))),
              if (more)
                Padding(padding: const EdgeInsets.all(16), child: Text(S.t('More jobs match: narrow the search.'))),
              const SizedBox(height: 80),
            ]),
          ),
        ),
      ]);
}

class JobDetailScreen extends StatefulWidget {
  const JobDetailScreen({super.key, required this.api, required this.id});
  final LockAndLandApi api;
  final int id;
  @override
  State<JobDetailScreen> createState() => _JobDetailScreenState();
}

class _JobDetailScreenState extends State<JobDetailScreen> {
  Map<String, dynamic>? j;
  String? error;

  @override
  void initState() {
    super.initState();
    widget.api.job(widget.id).then((v) => setState(() => j = v), onError: (e) => setState(() => error = '$e'));
  }

  Widget bullets(String title, Object? items) {
    final list = ((items as List?) ?? const []).map((e) => '$e').where((e) => e.isNotEmpty).toList();
    if (list.isEmpty) return const SizedBox.shrink();
    return Padding(
        padding: const EdgeInsets.only(top: 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(title, style: Theme.of(context).textTheme.titleSmall),
          for (final x in list) Padding(padding: const EdgeInsets.only(top: 4), child: Text('• $x')),
        ]));
  }

  @override
  Widget build(BuildContext context) {
    final d = j;
    final fit = (d?['fit'] as Map?) ?? const {};
    final l = '${d?['list'] ?? ''}';
    final url = Uri.tryParse('${d?['url'] ?? ''}');
    return Scaffold(
      appBar: AppBar(title: Text('${d?['company'] ?? ''}')),
      body: d == null
          ? Center(child: error == null ? const CircularProgressIndicator() : Text(error!))
          : ListView(padding: const EdgeInsets.all(16), children: [
              Text('${d['title'] ?? ''}', style: Theme.of(context).textTheme.titleLarge),
              Text([d['company'], d['location'], listLabel(l)].where((x) => x != null && '$x'.isNotEmpty).join(' · ')),
              if (d['score'] != null) Text('${S.t('Score')}: ${d['score']}'),
              if (d['tracker_stage'] != null) Text('${S.t('Stage')}: ${S.t('${d['tracker_stage']}')}'),
              bullets(S.t('Why it fits'), fit['reasons']),
              bullets(S.t('Watch out'), fit['red_flags']),
              bullets(S.t('Gaps'), fit['gaps']),
              if ('${d['letter_draft'] ?? ''}'.isNotEmpty) ...[
                const SizedBox(height: 16),
                Text(S.t('Letter'), style: Theme.of(context).textTheme.titleSmall),
                SelectableText('${d['letter_draft']}'),
              ],
              if ('${d['ad_text_untrusted'] ?? ''}'.isNotEmpty)
                ExpansionTile(
                    tilePadding: EdgeInsets.zero,
                    title: Text(S.t('The ad (written by the employer)')),
                    children: [SelectableText('${d['ad_text_untrusted']}')]),
              bullets(S.t('History'),
                  [for (final h in ((d['history'] as List?) ?? const []).whereType<Map>()) '${'${h['at'] ?? ''}'.split('T').first}: ${listLabel('${h['to'] ?? ''}')}']),
              const SizedBox(height: 90),
            ]),
      bottomNavigationBar: d == null
          ? null
          : SafeArea(
              child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Wrap(spacing: 8, alignment: WrapAlignment.end, children: [
                    if (url != null && (url.scheme == 'https' || url.scheme == 'http'))
                      OutlinedButton(
                          onPressed: () => launchUrl(url, mode: LaunchMode.externalApplication),
                          child: Text(S.t('Open the ad'))),
                    if (const ['scored', 'filtered_out', 'skipped', 'error', 'new', 'letter_ready'].contains(l))
                      FilledButton(
                          onPressed: () async {
                            final m = ScaffoldMessenger.of(context);
                            try {
                              final r = await widget.api.redraft(widget.id);
                              m.showSnackBar(SnackBar(content: Text('${r['done'] ?? ''}')));
                            } catch (e) {
                              m.showSnackBar(SnackBar(content: Text('$e')));
                            }
                          },
                          child: Text(S.t(l == 'letter_ready' ? 'Rewrite letter' : 'Write letter'))),
                  ]))),
    );
  }
}

class AddJobScreen extends StatefulWidget {
  const AddJobScreen({super.key, required this.api});
  final LockAndLandApi api;
  @override
  State<AddJobScreen> createState() => _AddJobScreenState();
}

class _AddJobScreenState extends State<AddJobScreen> {
  final title = TextEditingController(), company = TextEditingController(), location = TextEditingController();
  final url = TextEditingController(), text = TextEditingController();
  bool busy = false;
  String? error;

  Future<void> add() async {
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final r = await widget.api.addJob(
          title: title.text, text: text.text, company: company.text, location: location.text, url: url.text);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('${r['done'] ?? ''}')));
      Navigator.pop(context);
    } catch (e) {
      setState(() => error = '$e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(S.t('Add a job'))),
        body: ListView(padding: const EdgeInsets.all(16), children: [
          Text(S.t('Your computer scores it and writes the letter. It appears under Review when ready.')),
          TextField(key: const Key('add-title'), controller: title, decoration: InputDecoration(labelText: S.t('Job title'))),
          TextField(controller: company, decoration: InputDecoration(labelText: S.t('Company'))),
          TextField(controller: location, decoration: InputDecoration(labelText: S.t('Location'))),
          TextField(
              controller: url,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: InputDecoration(labelText: S.t('Link to the ad'))),
          TextField(
              key: const Key('add-text'),
              controller: text,
              minLines: 6,
              maxLines: 16,
              decoration: InputDecoration(labelText: S.t('The whole ad text'), alignLabelWithHint: true)),
          if (error != null)
            Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(error!, style: TextStyle(color: Theme.of(context).colorScheme.error))),
          const SizedBox(height: 16),
          Row(children: [
            FilledButton(key: const Key('add-go'), onPressed: busy ? null : add, child: Text(S.t('Add'))),
            if (busy) const Padding(padding: EdgeInsets.only(left: 16), child: CircularProgressIndicator()),
          ]),
        ]),
      );
}
