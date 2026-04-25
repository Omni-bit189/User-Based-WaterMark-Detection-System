import 'dart:ui_web' as ui_web;
import 'package:flutter/material.dart';
import 'dart:js_interop';
import 'package:web/web.dart' as web;

/// A Flutter Web widget that plays HLS streams using hls.js.
class HlsPlayerWidget extends StatefulWidget {
  final String manifestUrl;

  const HlsPlayerWidget({super.key, required this.manifestUrl});

  @override
  State<HlsPlayerWidget> createState() => _HlsPlayerWidgetState();
}

class _HlsPlayerWidgetState extends State<HlsPlayerWidget> {
  late String _viewId;
  bool _isReady = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _viewId = 'hls-player-${DateTime.now().millisecondsSinceEpoch}';
    _registerView();
  }

  void _registerView() {
    ui_web.platformViewRegistry.registerViewFactory(
      _viewId,
      (int viewId) {
        // Create a container div
        final container = web.document.createElement('div') as web.HTMLDivElement;
        container.style
          ..width = '100%'
          ..height = '100%'
          ..backgroundColor = '#0F172A'
          ..borderRadius = '12px'
          ..overflow = 'hidden'
          ..display = 'flex'
          ..alignItems = 'center'
          ..justifyContent = 'center';

        // Create the video element
        final video = web.document.createElement('video') as web.HTMLVideoElement;
        video.style
          ..width = '100%'
          ..height = '100%'
          ..objectFit = 'contain';
        video.controls = true;
        video.autoplay = false;
        video.setAttribute('playsinline', '');

        container.appendChild(video);

        // Initialize HLS.js
        _initHls(video);

        return container;
      },
    );

    setState(() => _isReady = true);
  }

  void _initHls(web.HTMLVideoElement video) {
    // Use JS interop to call hls.js
    final hlsSupported = _hlsIsSupported();

    if (hlsSupported) {
      final hls = _createHls();
      _hlsLoadSource(hls, widget.manifestUrl);
      _hlsAttachMedia(hls, video);
    } else if (video.canPlayType('application/vnd.apple.mpegurl').isNotEmpty) {
      // Native HLS support (Safari)
      video.src = widget.manifestUrl;
    } else {
      setState(() => _error = 'HLS is not supported in this browser.');
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_error != null) {
      return Container(
        height: 300,
        decoration: BoxDecoration(
          color: const Color(0xFF0F172A),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: const Color(0xFFEF4444).withValues(alpha: 0.3)),
        ),
        child: Center(
          child: Text(
            _error!,
            style: const TextStyle(color: Color(0xFFF87171)),
          ),
        ),
      );
    }

    if (!_isReady) {
      return Container(
        height: 300,
        decoration: BoxDecoration(
          color: const Color(0xFF0F172A),
          borderRadius: BorderRadius.circular(12),
        ),
        child: const Center(
          child: CircularProgressIndicator(color: Color(0xFF3B82F6)),
        ),
      );
    }

    return ClipRRect(
      borderRadius: BorderRadius.circular(12),
      child: SizedBox(
        height: 360,
        child: HtmlElementView(viewType: _viewId),
      ),
    );
  }
}

// ---- JS Interop helpers for hls.js ----

@JS('Hls.isSupported')
external bool _hlsIsSupported();

@JS('Hls')
extension type _HlsJs._(JSObject _) implements JSObject {
  external _HlsJs();
  external void loadSource(String src);
  external void attachMedia(web.HTMLVideoElement media);
}

_HlsJs _createHls() => _HlsJs();

void _hlsLoadSource(_HlsJs hls, String url) => hls.loadSource(url);
void _hlsAttachMedia(_HlsJs hls, web.HTMLVideoElement video) =>
    hls.attachMedia(video);
