import 'package:flutter_test/flutter_test.dart';
import 'package:lockandland/api.dart';
import 'package:lockandland/main.dart';
import 'package:lockandland/pairing.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  group('pairing code', () {
    final good = Pairing(
        hosts: ['192.168.1.20', '100.64.1.2'], port: 8503, token: 'x' * 43, fingerprint: 'a' * 64, name: 'PC');

    test('round trip', () {
      final p = Pairing.parse(good.encode());
      expect(p.hosts, ['192.168.1.20', '100.64.1.2']);
      expect(p.port, 8503);
      expect(p.fingerprint, 'a' * 64);
      expect(p.candidates(extra: ['10.0.2.2']), ['192.168.1.20', '100.64.1.2', '10.0.2.2']);
    });

    test('refuses other text', () {
      for (final bad in ['', 'hello', 'LL1:', 'LL1:!!!!', 'LL2:abc', 'https://example.com']) {
        expect(() => Pairing.parse(bad), throwsFormatException, reason: bad);
      }
    });

    test('drops hosts that could change the URL', () {
      final p = Pairing(
          hosts: ['192.168.1.20', 'evil.example/path', 'user@host', '1.2.3.4:99'],
          port: 8503, token: 'x' * 43, fingerprint: 'b' * 64, name: 'PC');
      expect(Pairing.parse(p.encode()).hosts, ['192.168.1.20']);
    });

    test('pin compares the certificate hash', () {
      // sha256 of the bytes 1,2,3
      const fp = '039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81';
      expect(LinkApi.pinMatches([1, 2, 3], fp), isTrue);
      expect(LinkApi.pinMatches([1, 2, 4], fp), isFalse);
    });
  });

  testWidgets('demo: review, skip, apply guard for email, tracker', (tester) async {
    final api = DemoApi();
    await tester.pumpWidget(LockAndLandApp(api: api));
    await tester.pumpAndSettle();
    expect(find.text('IT Systems Administrator'), findsOneWidget);

    await tester.tap(find.text('IT Lead'));
    await tester.pumpAndSettle();
    expect(find.text('Email application: approve it on the computer.'), findsOneWidget);
    await tester.tap(find.text('Skip'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('location'));
    await tester.pumpAndSettle();
    expect(find.text('IT Lead'), findsNothing);

    await tester.tap(find.text('Tracker'));
    await tester.pumpAndSettle();
    expect(find.text('Service Desk Lead'), findsOneWidget);
    expect(find.text('interview'), findsOneWidget);
  });

  testWidgets('demo: all jobs search and add a job', (tester) async {
    await tester.pumpWidget(LockAndLandApp(api: DemoApi()));
    await tester.pumpAndSettle();
    await tester.tap(find.text('All jobs'));
    await tester.pumpAndSettle();
    expect(find.text('Service Desk Lead'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('search')), 'okta');
    await tester.testTextInput.receiveAction(TextInputAction.search);
    await tester.pumpAndSettle();
    expect(find.text('Identity Engineer (Okta)'), findsOneWidget);
    expect(find.text('Service Desk Lead'), findsNothing);
    await tester.tap(find.text('Identity Engineer (Okta)'));
    await tester.pumpAndSettle();
    expect(find.text('Why it fits'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('History'), 300,
        scrollable: find.descendant(of: find.byType(JobDetailScreen), matching: find.byType(Scrollable)).first);
    expect(find.text('History'), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();

    await tester.tap(find.text('Add a job'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('add-title')), 'Platform Engineer');
    await tester.enterText(find.byKey(const Key('add-text')), 'too short');
    await tester.tap(find.byKey(const Key('add-go')));
    await tester.pumpAndSettle();
    expect(find.textContaining('too short to tailor'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('add-text')), 'An invented ad. ' * 12);
    await tester.tap(find.byKey(const Key('add-go')));
    await tester.pumpAndSettle();
    expect(find.text('Add a job'), findsOneWidget); // back on the list (the button)
  });
}
