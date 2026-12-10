import 'dart:ui' show PlatformDispatcher;

/// English and Spanish, following the phone's language. Texts from Lock & Land itself (messages, reasons) come
/// already in the language set on the computer.
class S {
  static bool es = PlatformDispatcher.instance.locale.languageCode == 'es';

  static String t(String en) => es ? (_es[en] ?? en) : en;

  static const _es = {
    'Review': 'Revisar',
    'Waiting': 'Pendientes',
    'Tracker': 'Seguimiento',
    'Pair with your computer': 'Emparejar con tu ordenador',
    'On your computer, open Lock & Land > Configuration > Phone app, turn the phone link on, then scan the code.':
        'En tu ordenador, abre Lock & Land > Configuración > App del móvil, activa la conexión y escanea el código.',
    'Scan the code': 'Escanear el código',
    'Paste the code': 'Pegar el código',
    'Pairing code': 'Código de emparejamiento',
    'Pair': 'Emparejar',
    'Try the demo': 'Probar la demo',
    'Invented jobs, nothing is sent anywhere.': 'Ofertas inventadas, no se envía nada a ningún sitio.',
    'Computer address (optional)': 'Dirección del ordenador (opcional)',
    'Only if the phone cannot find the computer, e.g. 10.0.2.2 in the Android emulator.':
        'Solo si el móvil no encuentra el ordenador, p. ej. 10.0.2.2 en el emulador de Android.',
    'Nothing to review.': 'Nada que revisar.',
    'Nothing waiting for you.': 'Nada pendiente.',
    'No applications yet.': 'Aún no hay candidaturas.',
    'Apply': 'Postular',
    'Skip': 'Descartar',
    'Rewrite letter': 'Reescribir carta',
    'Why skip it?': '¿Por qué la descartas?',
    'Letter': 'Carta',
    'Why it fits': 'Por qué encaja',
    'Watch out': 'Ojo',
    'Gaps': 'Lo que falta',
    'Open the ad': 'Abrir la oferta',
    'Copy the letter': 'Copiar la carta',
    'I applied': 'Ya me postulé',
    'Copied': 'Copiado',
    'Email application: approve it on the computer.': 'Candidatura por email: apruébala en el ordenador.',
    'Approve anyway': 'Aprobar igualmente',
    'Cancel': 'Cancelar',
    'Unpair this phone': 'Desemparejar este móvil',
    'Connected to': 'Conectado a',
    'Retry': 'Reintentar',
    'Stage': 'Etapa',
    'applied': 'postulado',
    'interview': 'entrevista',
    'offer': 'oferta',
    'rejected': 'rechazado',
    'withdrawn': 'retirado',
    'Score': 'Puntuación',
    'Settings': 'Ajustes',
    'Point the camera at the code on your computer.': 'Apunta la cámara al código de tu ordenador.',
    'That is not a Lock & Land pairing code': 'Eso no es un código de emparejamiento de Lock & Land',
    'Letter copied. Apply in the browser, then come back and press I applied.':
        'Carta copiada. Postúlate en el navegador y vuelve para pulsar Ya me postulé.',
  };
}
