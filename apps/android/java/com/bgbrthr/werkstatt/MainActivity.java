package com.bgbrthr.werkstatt;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

/** Werkstatt-App: Vollbild-WebView auf die KFZ-Zentrale (https://kfz.schmapfel.app).
 *  Kein App-Login; Cloudflare Access schuetzt den Zugang. localStorage bleibt persistent.
 *  Offline: assets/offline.html mit Retry-Link. Zurueck-Taste: WebView-History,
 *  doppelt druecken = beenden. */
public class MainActivity extends Activity {

    private static final String URL = "https://kfz.schmapfel.app";
    private WebView web;
    private long lastBack = 0;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setSupportZoom(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.setBackgroundColor(0xFF11151C);
        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(web, true);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                return false; // alles laeuft im WebView
            }
            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) {
                    web.loadUrl("file:///android_asset/offline.html");
                }
            }
        });
        setContentView(web);
        web.loadUrl(URL);
    }

    @Override
    protected void onPause() {
        super.onPause();
        // Cookies (z. B. Cloudflare Access) sofort persistieren
        CookieManager.getInstance().flush();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) { web.goBack(); return; }
        long now = System.currentTimeMillis();
        if (now - lastBack < 2500) super.onBackPressed();
        else { lastBack = now; Toast.makeText(this, "Nochmal drücken zum Beenden", Toast.LENGTH_SHORT).show(); }
    }
}
