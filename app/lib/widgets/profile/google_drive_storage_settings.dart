import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_web_auth_2/flutter_web_auth_2.dart';
import 'package:http/http.dart' as http;
import 'package:papyrus/media/media_upload_queue.dart';
import 'package:papyrus/providers/auth_provider.dart';
import 'package:papyrus/providers/sync_settings_provider.dart';
import 'package:provider/provider.dart';

class GoogleDriveStorageSettings extends StatefulWidget {
  const GoogleDriveStorageSettings({super.key});

  @override
  State<GoogleDriveStorageSettings> createState() => _GoogleDriveStorageSettingsState();
}

class _GoogleDriveStorageSettingsState extends State<GoogleDriveStorageSettings> {
  static const _desktopOAuthRedirectUri = 'http://localhost:43821/auth/callback';

  bool get _usesDesktopLoopbackOAuth =>
      !kIsWeb && (defaultTargetPlatform == TargetPlatform.linux || defaultTargetPlatform == TargetPlatform.windows);

  String get _redirectUri => _usesDesktopLoopbackOAuth ? _desktopOAuthRedirectUri : 'papyrus://auth/callback';

  bool _loading = true;
  bool _working = false;
  bool _connected = false;
  String? _email;
  String? _error;

  Uri _endpoint(BuildContext context, String path) =>
      context.read<SyncSettingsProvider>().activeApiConfig.endpoint('/google-drive$path');

  Map<String, String> _headers(String token) => {
    'Authorization': 'Bearer $token',
    'Accept': 'application/json',
    'Content-Type': 'application/json',
  };

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _refresh());
  }

  Future<void> _refresh() async {
    if (!mounted) {
      return;
    }

    try {
      final result = await context.read<AuthProvider>().withFreshAccessToken((token) async {
        final response = await http.get(_endpoint(context, '/status'), headers: _headers(token));

        if (response.statusCode != 200) {
          throw Exception('Status unavailable');
        }

        return jsonDecode(response.body) as Map<String, dynamic>;
      });

      if (!mounted) {
        return;
      }

      setState(() {
        _connected = result['connected'] == true;
        _email = result['drive_email'] as String?;
        _error = null;
        _loading = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = 'Google Drive status is unavailable.';
        });
      }
    }
  }

  Future<void> _connect() async {
    setState(() {
      _working = true;
      _error = null;
    });

    try {
      final response = await context.read<AuthProvider>().withFreshAccessToken(
        (token) => http.post(
          _endpoint(context, '/connect'),
          headers: _headers(token),
          body: jsonEncode({'redirect_uri': _redirectUri}),
        ),
      );

      if (response.statusCode != 200) {
        throw Exception('Could not start authorization');
      }

      final url = (jsonDecode(response.body) as Map<String, dynamic>)['authorization_url'] as String;
      final callback = await FlutterWebAuth2.authenticate(
        url: url,
        callbackUrlScheme: _usesDesktopLoopbackOAuth ? _desktopOAuthRedirectUri : 'papyrus',
        options: const FlutterWebAuth2Options(useWebview: false),
      );

      if (Uri.parse(callback).queryParameters['google_drive'] != 'connected') {
        throw Exception('Google Drive connection was not completed');
      }

      await _refresh();

      if (mounted) {
        await context.read<MediaUploadQueue>().requestProcessing();
      }
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Could not connect Google Drive. Please try again.');
      }
    } finally {
      if (mounted) {
        setState(() => _working = false);
      }
    }
  }

  Future<void> _disconnect() async {
    setState(() {
      _working = true;
      _error = null;
    });

    try {
      await context.read<AuthProvider>().withFreshAccessToken((token) async {
        final response = await http.delete(_endpoint(context, '/connection'), headers: _headers(token));

        if (response.statusCode != 204) {
          throw Exception('Disconnect failed');
        }
      });

      if (mounted) {
        setState(() {
          _connected = false;
          _email = null;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Could not disconnect Google Drive.');
      }
    } finally {
      if (mounted) {
        setState(() => _working = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: Icon(Icons.cloud_outlined, color: colors.primary),
            title: const Text('Google Drive'),
            subtitle: Text(
              _loading
                  ? 'Checking connection…'
                  : _connected
                  ? 'Connected${_email == null ? '' : ' · $_email'} · New uploads go to Papyrus Library'
                  : 'Connect Drive for your Papyrus Library folder',
            ),
            trailing: _loading || _working
                ? const SizedBox(
                    width: 20,
                    height: 20,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : TextButton(
                    onPressed: _connected ? _disconnect : _connect,
                    child: Text(_connected ? 'Disconnect' : 'Connect'),
                  ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(left: 16),
              child: Text(_error!, style: TextStyle(color: colors.error)),
            ),
          if (_connected)
            const Padding(
              padding: EdgeInsets.only(left: 16, bottom: 8),
              child: Text(
                'Disconnecting keeps your files in Google Drive, but Papyrus cannot access them again until you reconnect the same account.',
              ),
            ),
        ],
      ),
    );
  }
}
