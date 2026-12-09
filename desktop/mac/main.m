// Quicksilver for macOS: native windows around the system WebKit (WKWebView), with the same HTML toolbar and sidebar as the other platforms.
// Chrome extensions use WebKit's WKWebExtension (macOS 15.4 and newer). Tor windows need macOS 14 (proxy support in WKWebsiteDataStore).
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
#import <Network/Network.h>
#import <CommonCrypto/CommonDigest.h>
#import <objc/message.h>
#import <objc/runtime.h>
#include <arpa/inet.h>
#include <ctype.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#ifndef QS_VERSION
#define QS_VERSION "0.0.0"
#endif

static const CGFloat SIDEBAR = 232, TOOLBAR = 52;
static NSString* const RELEASE_API = @"https://api.github.com/repos/metalllworks/Quicksilver/releases/latest";
static NSString* const RELEASE_PAGE = @"https://github.com/metalllworks/Quicksilver/releases/latest";

@class QSWin, QSTab;
static NSMutableArray<QSWin*>* wins;
static QSWin* lastWin;
static NSMutableDictionary* prefs;
static NSArray<NSArray<NSString*>*>* ENGINES;
static NSString* NEWTAB;
static WKContentRuleList* blocker;
static BOOL selftest;
static NSString* selftestOut;
static NSMutableDictionary* results;
static int nextTabId = 1, nextWinId = 1;

static NSString* dataDir(void)
{
    NSString* d = [NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, YES).firstObject stringByAppendingPathComponent:@"Quicksilver"];
    [NSFileManager.defaultManager createDirectoryAtPath:d withIntermediateDirectories:YES attributes:nil error:nil];
    return d;
}
static NSString* res(NSString* rel) { return [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:rel]; }
static id readJSON(NSString* path)
{
    NSData* d = [NSData dataWithContentsOfFile:path];
    return d ? [NSJSONSerialization JSONObjectWithData:d options:NSJSONReadingMutableContainers error:nil] : nil;
}
static void writeJSON(NSString* path, id obj)
{
    NSData* d = [NSJSONSerialization dataWithJSONObject:obj options:0 error:nil];
    [d writeToFile:path atomically:YES];
}
static NSString* jsonText(id obj)
{
    if (!obj) return @"null";
    NSData* d = [NSJSONSerialization dataWithJSONObject:obj options:NSJSONWritingFragmentsAllowed error:nil];
    return d ? [[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding] : @"null";
}
static void savePrefs(void) { writeJSON([dataDir() stringByAppendingPathComponent:@"prefs.json"], prefs); }
static void note(NSString* key, id value)
{
    if (!selftest) return;
    if (!results[@"notes"]) results[@"notes"] = [NSMutableDictionary dictionary];
    results[@"notes"][key] = value ?: [NSNull null];
}
static NSString* sha256hex(NSData* d)
{
    unsigned char h[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(d.bytes, (CC_LONG)d.length, h);
    NSMutableString* s = [NSMutableString string];
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) [s appendFormat:@"%02x", h[i]];
    return s;
}
static NSString* pngDataURL(NSImage* img, CGFloat size)
{
    if (!img) return @"";
    NSBitmapImageRep* rep = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:(NSInteger)size pixelsHigh:(NSInteger)size bitsPerSample:8 samplesPerPixel:4
        hasAlpha:YES isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
    [NSGraphicsContext saveGraphicsState];
    NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
    [img drawInRect:NSMakeRect(0, 0, size, size) fromRect:NSZeroRect operation:NSCompositingOperationSourceOver fraction:1];
    [NSGraphicsContext restoreGraphicsState];
    NSData* png = [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
    return [@"data:image/png;base64," stringByAppendingString:[png base64EncodedStringWithOptions:0]];
}

static NSString* toUrl(NSString* text)
{
    NSString* s = [text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (!s.length) return nil;
    NSRegularExpression* (^re)(NSString*) = ^(NSString* p) { return [NSRegularExpression regularExpressionWithPattern:p options:NSRegularExpressionCaseInsensitive error:nil]; };
    BOOL (^has)(NSString*) = ^BOOL(NSString* p) { return [re(p) firstMatchInString:s options:0 range:NSMakeRange(0, s.length)] != nil; };
    if (has(@"^[a-z][\\w+.-]*:") && !has(@"^[\\w-]+\\.[\\w-]+:\\d")) return s;
    if (has(@"^localhost(:\\d+)?(/|$)") || has(@"^[^\\s/]+\\.[a-z]{2,}(:\\d+)?(/\\S*)?$") || has(@"^\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?(/|$)")) return [@"https://" stringByAppendingString:s];
    NSString* base = ENGINES[0][1];
    for (NSArray* e in ENGINES) if ([e[0] isEqual:prefs[@"engine"]]) base = e[1];
    return [base stringByAppendingString:[s stringByAddingPercentEncodingWithAllowedCharacters:NSCharacterSet.alphanumericCharacterSet]];
}

// ---------------------------------------------------------------- Tor
@interface QSTor : NSObject
@property (nonatomic) int port;
@property (nonatomic) BOOL ready;
@property (nonatomic, copy) NSString* status;
@property (nonatomic, strong) NSTask* task;
+ (instancetype)shared;
- (void)start;
@end

// ---------------------------------------------------------------- tabs and windows
@interface QSTab : NSObject <WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKWebExtensionTab>
@property (nonatomic, weak) QSWin* win;
@property (nonatomic, strong) WKWebView* view;
@property (nonatomic, copy) NSString* favicon;
@property (nonatomic, copy) NSString* pendingURL;
@property (nonatomic) int tid;
- (NSString*)url;
- (NSString*)title;
@end

@interface QSDragView : NSView
@end
@implementation QSDragView
- (BOOL)mouseDownCanMoveWindow { return YES; }
- (void)mouseDown:(NSEvent*)e
{
    if (e.clickCount == 2) [self.window performZoom:nil];
    else [self.window performWindowDragWithEvent:e];
}
@end

@interface QSWin : NSObject <NSWindowDelegate, WKScriptMessageHandler, WKNavigationDelegate, WKWebExtensionWindow>
@property (nonatomic, strong) NSWindow* window;
@property (nonatomic, strong) WKWebView* chrome;
@property (nonatomic, strong) QSDragView* drag;
@property (nonatomic, strong) NSMutableArray<QSTab*>* tabs;
@property (nonatomic, strong) QSTab* cur;
@property (nonatomic, strong) WKWebsiteDataStore* store;
@property (nonatomic) BOOL priv, tor;
@property (nonatomic) int menus, wid;
@property (nonatomic) NSRect popupAnchor;
- (instancetype)initPrivate:(BOOL)p tor:(BOOL)t;
- (QSTab*)newTab:(NSString*)url focus:(BOOL)focus;
- (QSTab*)adopt:(WKWebView*)v focus:(BOOL)focus;
- (void)select:(QSTab*)t;
- (void)close:(QSTab*)t;
- (void)layout;
- (void)sync;
- (void)emit:(NSString*)ch data:(id)d;
- (void)command:(NSString*)op arg:(id)a;
@end

static void refreshAll(void) { for (QSWin* w in wins) [w sync]; }
static QSWin* focusedWin(void)
{
    for (QSWin* w in wins) if (w.window.isKeyWindow) return w;
    return lastWin ?: wins.firstObject;
}
static QSWin* normalWin(void)
{
    QSWin* f = focusedWin();
    if (f && !f.priv) return f;
    for (QSWin* w in wins) if (!w.priv) return w;
    return nil;
}

// ---------------------------------------------------------------- extensions
@interface QSExt : NSObject <WKWebExtensionControllerDelegate>
@property (nonatomic, strong) WKWebExtensionController* controller API_AVAILABLE(macos(15.4));
@property (nonatomic, strong) NSMutableDictionary<NSString*, WKWebExtensionContext*>* contexts API_AVAILABLE(macos(15.4));
@property (nonatomic, strong) NSMutableDictionary* registry;
+ (instancetype)shared;
+ (BOOL)available;
- (void)start;
- (NSArray*)listFor:(QSWin*)w;
- (void)click:(NSString*)eid in:(QSWin*)w rect:(NSDictionary*)r;
- (void)addFolderFor:(QSWin*)w;
- (void)addFromStore:(NSString*)url in:(QSWin*)w;
- (void)setEnabled:(NSString*)eid on:(BOOL)on;
- (void)remove:(NSString*)eid;
- (void)installFolder:(NSString*)folder silently:(BOOL)quiet;
- (void)closePopups;
@end

static NSRegularExpression* storeRE(void)
{
    static NSRegularExpression* r;
    if (!r) r = [NSRegularExpression regularExpressionWithPattern:@"^https://(?:chromewebstore\\.google\\.com/detail/(?:[^/?#]+/)?|chrome\\.google\\.com/webstore/detail/(?:[^/?#]+/)?|microsoftedge\\.microsoft\\.com/addons/detail/(?:[^/?#]+/)?)([a-p]{32})" options:0 error:nil];
    return r;
}
static NSString* storeId(NSString* url)
{
    if (!url) return nil;
    NSTextCheckingResult* m = [storeRE() firstMatchInString:url options:0 range:NSMakeRange(0, url.length)];
    return m ? [url substringWithRange:[m rangeAtIndex:1]] : nil;
}

// ---------------------------------------------------------------- QSTab
@implementation QSTab
- (NSString*)url
{
    NSString* u = self.view.URL.absoluteString;
    return u.length ? u : (self.pendingURL ?: @"");
}
- (NSString*)title { return self.view.title ?: @""; }

- (void)observeValueForKeyPath:(NSString*)kp ofObject:(id)o change:(NSDictionary*)c context:(void*)ctx
{
    [self.win sync];
    if (@available(macOS 15.4, *)) {
        if (self.win.priv) return;
        WKWebExtensionTabChangedProperties p = [kp isEqual:@"title"] ? WKWebExtensionTabChangedPropertiesTitle : [kp isEqual:@"URL"] ? WKWebExtensionTabChangedPropertiesURL
            : [kp isEqual:@"loading"] ? WKWebExtensionTabChangedPropertiesLoading : WKWebExtensionTabChangedPropertiesNone;
        if (p != WKWebExtensionTabChangedPropertiesNone) [QSExt.shared.controller didChangeTabProperties:p forTab:self];
    }
}
- (void)watch
{
    for (NSString* k in @[ @"title", @"URL", @"loading", @"canGoBack", @"canGoForward" ]) [self.view addObserver:self forKeyPath:k options:0 context:nil];
}
- (void)unwatch
{
    for (NSString* k in @[ @"title", @"URL", @"loading", @"canGoBack", @"canGoForward" ]) [self.view removeObserver:self forKeyPath:k];
}

// navigation
- (void)webView:(WKWebView*)wv decidePolicyForNavigationAction:(WKNavigationAction*)a decisionHandler:(void (^)(WKNavigationActionPolicy))h
{
    NSString* scheme = a.request.URL.scheme.lowercaseString;
    if (!scheme || [@[ @"http", @"https", @"about", @"data", @"blob", @"file", @"webkit-extension" ] containsObject:scheme]) {
        if (a.shouldPerformDownload) return h(WKNavigationActionPolicyDownload);
        return h(WKNavigationActionPolicyAllow);
    }
    h(WKNavigationActionPolicyCancel);
    if (!a.targetFrame.isMainFrame && a.targetFrame) return;
    NSAlert* al = [NSAlert new];
    al.messageText = [NSString stringWithFormat:@"Open this %@: link in another app?", scheme];
    al.informativeText = a.request.URL.absoluteString;
    [al addButtonWithTitle:@"Open"];
    [al addButtonWithTitle:@"Cancel"];
    if (!selftest && [al runModal] == NSAlertFirstButtonReturn) [NSWorkspace.sharedWorkspace openURL:a.request.URL];
}
- (void)webView:(WKWebView*)wv decidePolicyForNavigationResponse:(WKNavigationResponse*)r decisionHandler:(void (^)(WKNavigationResponsePolicy))h
{
    h(r.canShowMIMEType || !r.isForMainFrame ? WKNavigationResponsePolicyAllow : WKNavigationResponsePolicyDownload);
}
- (void)webView:(WKWebView*)wv navigationAction:(WKNavigationAction*)a didBecomeDownload:(WKDownload*)d { d.delegate = self; }
- (void)webView:(WKWebView*)wv navigationResponse:(WKNavigationResponse*)r didBecomeDownload:(WKDownload*)d { d.delegate = self; }
- (void)download:(WKDownload*)d decideDestinationUsingResponse:(NSURLResponse*)r suggestedFilename:(NSString*)name completionHandler:(void (^)(NSURL*))h
{
    NSString* dir = [NSSearchPathForDirectoriesInDomains(NSDownloadsDirectory, NSUserDomainMask, YES) firstObject];
    NSString* base = name.lastPathComponent.length ? name.lastPathComponent : @"download";
    NSString* path = [dir stringByAppendingPathComponent:base];
    for (int i = 1; [NSFileManager.defaultManager fileExistsAtPath:path]; i++)
        path = [dir stringByAppendingPathComponent:[NSString stringWithFormat:@"%@ (%d)%@%@", base.stringByDeletingPathExtension, i, base.pathExtension.length ? @"." : @"", base.pathExtension]];
    objc_setAssociatedObject(d, "path", path, OBJC_ASSOCIATION_RETAIN);
    h([NSURL fileURLWithPath:path]);
}
- (void)downloadDidFinish:(WKDownload*)d
{
    NSString* path = objc_getAssociatedObject(d, "path");
    if (path) [NSWorkspace.sharedWorkspace activateFileViewerSelectingURLs:@[ [NSURL fileURLWithPath:path] ]];
}
- (void)download:(WKDownload*)d didFailWithError:(NSError*)e resumeData:(NSData*)rd {}

- (void)webView:(WKWebView*)wv didStartProvisionalNavigation:(WKNavigation*)n { [self.win sync]; }
- (void)webView:(WKWebView*)wv didCommitNavigation:(WKNavigation*)n
{
    self.favicon = nil;
    self.pendingURL = nil;
    [self.win sync];
}
- (void)webView:(WKWebView*)wv didFinishNavigation:(WKNavigation*)n
{
    [self.win sync];
    NSString* js = @"(() => { const l = [...document.querySelectorAll('link[rel~=icon]')].map(x => x.href).filter(Boolean); return l[0] || (location.protocol.startsWith('http') ? location.origin + '/favicon.ico' : ''); })()";
    __weak QSTab* me = self;
    [wv evaluateJavaScript:js completionHandler:^(id r, NSError* e) {
        if ([r isKindOfClass:NSString.class] && [r length]) { me.favicon = r; [me.win sync]; }
    }];
}
- (void)failed:(NSError*)e
{
    [self.win sync];
    if ([e.domain isEqual:NSURLErrorDomain] && e.code == NSURLErrorCancelled) return;
    if ([e.domain isEqual:@"WebKitErrorDomain"] && (e.code == 102 || e.code == 204)) return;
    NSString* url = [e.userInfo[NSURLErrorFailingURLStringErrorKey] description] ?: [e.userInfo[NSURLErrorFailingURLErrorKey] absoluteString];
    if (![url hasPrefix:@"http"]) return;
    NSString* what = e.localizedDescription;
    if (self.win.tor && !QSTor.shared.ready) what = [@"Tor isn't connected yet. " stringByAppendingString:what];
    NSString* esc = [[[what stringByReplacingOccurrencesOfString:@"&" withString:@"&amp;"] stringByReplacingOccurrencesOfString:@"<" withString:@"&lt;"] stringByReplacingOccurrencesOfString:@">" withString:@"&gt;"];
    NSString* eurl = [[url stringByReplacingOccurrencesOfString:@"&" withString:@"&amp;"] stringByReplacingOccurrencesOfString:@"<" withString:@"&lt;"];
    NSString* html = [NSString stringWithFormat:@"<!doctype html><meta charset=utf-8><title>Can't open this page</title><style>body{font:15px -apple-system,system-ui;background:#0a0e0c;color:#dfe7e2;display:grid;place-items:center;height:90vh;margin:0}main{max-width:560px;padding:24px}h1{font-size:22px}p{color:#9fb0a6;word-break:break-word}</style><main><h1>Quicksilver can't open this page</h1><p>%@</p><p>%@</p></main>", eurl, esc];
    [self.view loadHTMLString:html baseURL:[NSURL URLWithString:@"about:blank"]];
}
- (void)webView:(WKWebView*)wv didFailProvisionalNavigation:(WKNavigation*)n withError:(NSError*)e { [self failed:e]; }
- (void)webView:(WKWebView*)wv didFailNavigation:(WKNavigation*)n withError:(NSError*)e { [self.win sync]; }
- (void)webViewWebContentProcessDidTerminate:(WKWebView*)wv { [wv reload]; }

// UI
- (WKWebView*)webView:(WKWebView*)wv createWebViewWithConfiguration:(WKWebViewConfiguration*)c forNavigationAction:(WKNavigationAction*)a windowFeatures:(WKWindowFeatures*)f
{
    WKWebView* v = [[WKWebView alloc] initWithFrame:NSZeroRect configuration:c];
    [self.win adopt:v focus:YES];
    return v;
}
- (void)webViewDidClose:(WKWebView*)wv { [self.win close:self]; }
- (void)webView:(WKWebView*)wv runJavaScriptAlertPanelWithMessage:(NSString*)m initiatedByFrame:(WKFrameInfo*)f completionHandler:(void (^)(void))h
{
    NSAlert* a = [NSAlert new];
    a.messageText = f.request.URL.host ?: @"This page says";
    a.informativeText = m;
    if (!selftest) [a beginSheetModalForWindow:self.win.window completionHandler:^(NSModalResponse r) { h(); }];
    else h();
}
- (void)webView:(WKWebView*)wv runJavaScriptConfirmPanelWithMessage:(NSString*)m initiatedByFrame:(WKFrameInfo*)f completionHandler:(void (^)(BOOL))h
{
    NSAlert* a = [NSAlert new];
    a.messageText = f.request.URL.host ?: @"This page asks";
    a.informativeText = m;
    [a addButtonWithTitle:@"OK"];
    [a addButtonWithTitle:@"Cancel"];
    if (!selftest) [a beginSheetModalForWindow:self.win.window completionHandler:^(NSModalResponse r) { h(r == NSAlertFirstButtonReturn); }];
    else h(NO);
}
- (void)webView:(WKWebView*)wv runJavaScriptTextInputPanelWithPrompt:(NSString*)p defaultText:(NSString*)d initiatedByFrame:(WKFrameInfo*)f completionHandler:(void (^)(NSString*))h
{
    NSAlert* a = [NSAlert new];
    a.messageText = f.request.URL.host ?: @"This page asks";
    a.informativeText = p;
    NSTextField* t = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 300, 24)];
    t.stringValue = d ?: @"";
    a.accessoryView = t;
    [a addButtonWithTitle:@"OK"];
    [a addButtonWithTitle:@"Cancel"];
    if (!selftest) [a beginSheetModalForWindow:self.win.window completionHandler:^(NSModalResponse r) { h(r == NSAlertFirstButtonReturn ? t.stringValue : nil); }];
    else h(nil);
}
- (void)webView:(WKWebView*)wv runOpenPanelWithParameters:(WKOpenPanelParameters*)p initiatedByFrame:(WKFrameInfo*)f completionHandler:(void (^)(NSArray<NSURL*>*))h
{
    NSOpenPanel* o = [NSOpenPanel openPanel];
    o.allowsMultipleSelection = p.allowsMultipleSelection;
    o.canChooseDirectories = p.allowsDirectories;
    [o beginSheetModalForWindow:self.win.window completionHandler:^(NSModalResponse r) { h(r == NSModalResponseOK ? o.URLs : nil); }];
}
- (void)webView:(WKWebView*)wv requestMediaCapturePermissionForOrigin:(WKSecurityOrigin*)o initiatedByFrame:(WKFrameInfo*)f type:(WKMediaCaptureType)t decisionHandler:(void (^)(WKPermissionDecision))h API_AVAILABLE(macos(12.0))
{
    h(self.win.tor ? WKPermissionDecisionDeny : WKPermissionDecisionPrompt);
}

// WKWebExtensionTab
- (id<WKWebExtensionWindow>)windowForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.win; }
- (NSUInteger)indexInWindowForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return [self.win.tabs indexOfObject:self]; }
- (WKWebView*)webViewForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.view; }
- (NSString*)titleForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.title; }
- (NSURL*)urlForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.view.URL; }
- (BOOL)isLoadingCompleteForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return !self.view.isLoading; }
- (BOOL)isSelectedForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.win.cur == self; }
- (BOOL)isPlayingAudioForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return NO; }
- (CGSize)sizeForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.view.bounds.size; }
- (double)zoomFactorForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.view.pageZoom; }
- (void)setZoomFactor:(double)z forWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { self.view.pageZoom = z; h(nil); }
- (void)loadURL:(NSURL*)u forWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { [self.view loadRequest:[NSURLRequest requestWithURL:u]]; h(nil); }
- (void)reloadFromOrigin:(BOOL)o forWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4))
{
    if (o) [self.view reloadFromOrigin:nil]; else [self.view reload];
    h(nil);
}
- (void)goBackForWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { [self.view goBack]; h(nil); }
- (void)goForwardForWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { [self.view goForward]; h(nil); }
- (void)activateForWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4))
{
    [self.win select:self];
    [self.win.window makeKeyAndOrderFront:nil];
    h(nil);
}
- (void)closeForWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { [self.win close:self]; h(nil); }
- (void)takeSnapshotUsingConfiguration:(WKSnapshotConfiguration*)conf forWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSImage*, NSError*))h API_AVAILABLE(macos(15.4))
{
    [self.view takeSnapshotWithConfiguration:conf completionHandler:h];
}
@end

// ---------------------------------------------------------------- QSWin
@implementation QSWin
- (instancetype)initPrivate:(BOOL)p tor:(BOOL)t
{
    self = [super init];
    _priv = p || t;
    _tor = t;
    _tabs = [NSMutableArray array];
    _wid = nextWinId++;
    _store = _priv ? [WKWebsiteDataStore nonPersistentDataStore] : [WKWebsiteDataStore defaultDataStore];
    if (t) {
        if (@available(macOS 14.0, *)) {
            nw_endpoint_t ep = nw_endpoint_create_host("127.0.0.1", [NSString stringWithFormat:@"%d", QSTor.shared.port].UTF8String);
            nw_proxy_config_t proxy = nw_proxy_config_create_socksv5(ep);
            _store.proxyConfigurations = @[ proxy ];
        }
    }
    NSRect frame = NSMakeRect(0, 0, 1280, 820);
    QSWin* from = focusedWin();
    _window = [[NSWindow alloc] initWithContentRect:frame styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable | NSWindowStyleMaskFullSizeContentView
                                            backing:NSBackingStoreBuffered defer:NO];
    _window.titlebarAppearsTransparent = YES;
    _window.titleVisibility = NSWindowTitleHidden;
    _window.minSize = NSMakeSize(640, 420);
    _window.releasedWhenClosed = NO;
    _window.delegate = self;
    _window.tabbingMode = NSWindowTabbingModeDisallowed;
    BOOL light = [prefs[@"mode"] isEqual:@"light"];
    _window.backgroundColor = light ? [NSColor colorWithRed:0.914 green:0.933 blue:0.922 alpha:1] : [NSColor colorWithRed:0.039 green:0.055 blue:0.047 alpha:1];
    if (from) [_window setFrameTopLeftPoint:NSMakePoint(NSMinX(from.window.frame) + 28, NSMaxY(from.window.frame) - 28)];
    else [_window center];

    WKWebViewConfiguration* c = [WKWebViewConfiguration new];
    [c.userContentController addScriptMessageHandler:self name:@"qs"];
    _chrome = [[WKWebView alloc] initWithFrame:_window.contentView.bounds configuration:c];
    [_chrome setValue:@NO forKey:@"drawsBackground"];
    _chrome.navigationDelegate = self;
    _chrome.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [_window.contentView addSubview:_chrome];
    _drag = [[QSDragView alloc] initWithFrame:NSZeroRect];
    [_window.contentView addSubview:_drag];
    NSString* q = [NSString stringWithFormat:@"?mac=1%@%@", _priv ? @"&private=1" : @"", t ? @"&tor=1" : @""];
    NSURL* ui = [NSURL fileURLWithPath:res(@"ui/chrome.html")];
    [_chrome loadFileURL:[NSURL URLWithString:[ui.absoluteString stringByAppendingString:q]] allowingReadAccessToURL:[NSURL fileURLWithPath:res(@"ui")]];
    [wins addObject:self];
    if (!_priv) {
        lastWin = self;
        if (@available(macOS 15.4, *)) if (QSExt.available) [QSExt.shared.controller didOpenWindow:self];
    }
    [self layout];
    [_window makeKeyAndOrderFront:nil];
    return self;
}
- (void)webView:(WKWebView*)wv didFinishNavigation:(WKNavigation*)n { [self sync]; }
- (void)webView:(WKWebView*)wv decidePolicyForNavigationAction:(WKNavigationAction*)a decisionHandler:(void (^)(WKNavigationActionPolicy))h
{
    h(a.request.URL.isFileURL ? WKNavigationActionPolicyAllow : WKNavigationActionPolicyCancel);
}
- (void)webViewWebContentProcessDidTerminate:(WKWebView*)wv { [wv reload]; }

- (WKWebViewConfiguration*)pageConfiguration
{
    WKWebViewConfiguration* c = [WKWebViewConfiguration new];
    c.websiteDataStore = self.store;
    if (@available(macOS 12.3, *)) c.preferences.elementFullscreenEnabled = YES;
    NSInteger major = NSProcessInfo.processInfo.operatingSystemVersion.majorVersion;
    c.applicationNameForUserAgent = [NSString stringWithFormat:@"Version/%ld.0 Safari/605.1.15", (long)(major >= 26 ? major : major + 3)];
    if (blocker && !self.tor) [c.userContentController addContentRuleList:blocker];
    if (self.tor) {
        SEL s = NSSelectorFromString(@"_setPeerConnectionEnabled:");
        if ([c.preferences respondsToSelector:s]) ((void (*)(id, SEL, BOOL))objc_msgSend)(c.preferences, s, NO);
        [c.userContentController addUserScript:[[WKUserScript alloc] initWithSource:@"delete window.RTCPeerConnection; delete window.webkitRTCPeerConnection; delete window.RTCDataChannel;"
                                                                    injectionTime:WKUserScriptInjectionTimeAtDocumentStart forMainFrameOnly:NO]];
    }
    if (@available(macOS 15.4, *)) if (!self.priv && QSExt.available) c.webExtensionController = QSExt.shared.controller;
    return c;
}
- (QSTab*)newTab:(NSString*)url focus:(BOOL)focus
{
    WKWebView* v = [[WKWebView alloc] initWithFrame:NSZeroRect configuration:[self pageConfiguration]];
    QSTab* t = [self adopt:v focus:focus];
    NSString* target = url.length ? url : NEWTAB;
    if (self.tor && !QSTor.shared.ready && ![target isEqual:NEWTAB]) { t.pendingURL = target; [self sync]; }
    else if ([target hasPrefix:@"file:"]) [v loadFileURL:[NSURL URLWithString:target] allowingReadAccessToURL:[NSURL fileURLWithPath:res(@"ui")]];
    else [v loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:target]]];
    return t;
}
- (QSTab*)adopt:(WKWebView*)v focus:(BOOL)focus
{
    QSTab* t = [QSTab new];
    t.win = self;
    t.view = v;
    t.tid = nextTabId++;
    v.navigationDelegate = t;
    v.UIDelegate = t;
    v.allowsBackForwardNavigationGestures = YES;
    v.allowsMagnification = YES;
    if (@available(macOS 13.3, *)) v.inspectable = YES;
    [t watch];
    [self.tabs addObject:t];
    if (@available(macOS 15.4, *)) if (!self.priv && QSExt.available) [QSExt.shared.controller didOpenTab:t];
    if (focus || !self.cur) [self select:t];
    [self sync];
    return t;
}
- (void)select:(QSTab*)t
{
    [QSExt.shared closePopups];
    QSTab* prev = self.cur;
    if (prev && prev != t) [prev.view removeFromSuperview];
    self.cur = t;
    if (self.menus) [self.window.contentView addSubview:t.view positioned:NSWindowBelow relativeTo:self.chrome];
    else [self.window.contentView addSubview:t.view positioned:NSWindowAbove relativeTo:self.chrome];
    [self layout];
    if (@available(macOS 15.4, *)) if (!self.priv && QSExt.available) [QSExt.shared.controller didActivateTab:t previousActiveTab:prev];
    if (!t.view.URL || [t.url isEqual:NEWTAB]) { [self.window makeFirstResponder:self.chrome]; [self emit:@"focus-url" data:nil]; }
    else [self.window makeFirstResponder:t.view];
    [self sync];
}
- (void)close:(QSTab*)t
{
    NSUInteger i = [self.tabs indexOfObject:t];
    if (i == NSNotFound) return;
    [self.tabs removeObjectAtIndex:i];
    if (@available(macOS 15.4, *)) if (!self.priv && QSExt.available) [QSExt.shared.controller didCloseTab:t windowIsClosing:NO];
    [t unwatch];
    [t.view removeFromSuperview];
    [t.view stopLoading];
    if (self.cur == t) { self.cur = nil; if (self.tabs.count) [self select:self.tabs[MIN(i, self.tabs.count - 1)]]; }
    if (!self.tabs.count) [self.window performClose:nil];
    else [self sync];
}
- (void)layout
{
    NSRect b = self.window.contentView.bounds;
    self.chrome.frame = b;
    self.drag.frame = NSMakeRect(0, NSHeight(b) - TOOLBAR, 222, TOOLBAR);
    if (self.cur) self.cur.view.frame = NSMakeRect(SIDEBAR, 0, MAX(0, NSWidth(b) - SIDEBAR), MAX(0, NSHeight(b) - TOOLBAR));
}
- (void)windowDidResize:(NSNotification*)n { [self layout]; }
- (void)windowDidBecomeKey:(NSNotification*)n
{
    if (self.priv) return;
    lastWin = self;
    if (@available(macOS 15.4, *)) if (QSExt.available) [QSExt.shared.controller didFocusWindow:self];
}
- (void)windowWillClose:(NSNotification*)n
{
    [QSExt.shared closePopups];
    if (@available(macOS 15.4, *)) {
        if (!self.priv && QSExt.available) {
            for (QSTab* t in self.tabs) [QSExt.shared.controller didCloseTab:t windowIsClosing:YES];
            [QSExt.shared.controller didCloseWindow:self];
        }
    }
    for (QSTab* t in [self.tabs copy]) { [t unwatch]; [t.view stopLoading]; [t.view removeFromSuperview]; }
    [self.tabs removeAllObjects];
    [self.chrome.configuration.userContentController removeScriptMessageHandlerForName:@"qs"];
    [wins removeObject:self];
    if (lastWin == self) lastWin = nil;
}
- (void)emit:(NSString*)ch data:(id)d
{
    NSString* js = [NSString stringWithFormat:@"window.__qsEmit && __qsEmit(%@, %@)", jsonText(ch), jsonText(d)];
    [self.chrome evaluateJavaScript:js completionHandler:nil];
}
- (void)overlay:(BOOL)on
{
    self.menus = MAX(0, self.menus + (on ? 1 : -1));
    if (self.cur) {
        [self.cur.view removeFromSuperview];
        [self.window.contentView addSubview:self.cur.view positioned:self.menus ? NSWindowBelow : NSWindowAbove relativeTo:self.chrome];
        [self layout];
    }
    [self emit:@"overlay" data:@(self.menus > 0)];
}
- (void)sync
{
    NSMutableArray* tabs = [NSMutableArray array];
    [self.tabs enumerateObjectsUsingBlock:^(QSTab* t, NSUInteger i, BOOL* stop) {
        NSString* u = t.url;
        BOOL nt = !u.length || [u isEqual:NEWTAB];
        [tabs addObject:@{ @"i" : @(i), @"title" : nt ? @"New Tab" : (t.title.length ? t.title : u), @"url" : nt ? @"" : u, @"icon" : t.favicon ?: @"", @"loading" : @(t.view.isLoading), @"current" : @(t == self.cur) }];
    }];
    NSMutableArray* engines = [NSMutableArray array];
    for (NSArray* e in ENGINES) [engines addObject:e[0]];
    NSString* cu = self.cur.url ?: @"";
    NSMutableDictionary* st = [@{ @"tabs" : tabs, @"back" : @(self.cur.view.canGoBack), @"fwd" : @(self.cur.view.canGoForward), @"loading" : @(self.cur.view.isLoading),
        @"url" : [cu isEqual:NEWTAB] ? @"" : cu, @"exts" : self.priv ? @[] : [QSExt.shared listFor:self], @"store" : @(!self.priv && storeId(cu) != nil),
        @"engine" : prefs[@"engine"] ?: @"Google", @"engines" : engines, @"mode" : prefs[@"mode"] ?: @"dark", @"accent" : prefs[@"accent"] ?: @"#8fb39b" } mutableCopy];
    if (!QSExt.available) st[@"extNote"] = @"Chrome extensions in Quicksilver need macOS 15.4 or newer, because they run on the system's WebKit. Everything else works on this Mac.";
    if (self.tor) {
        NSString* ts = QSTor.shared.status;
        if (ts.length) st[@"tor"] = ts;
    }
    [self emit:@"state" data:st];
    NSString* t = self.cur.title;
    NSString* title = t.length && ![cu isEqual:NEWTAB] ? [t stringByAppendingString:@" — Quicksilver"] : @"Quicksilver";
    if (self.tor) title = [title stringByAppendingString:@" (Tor)"];
    else if (self.priv) title = [title stringByAppendingString:@" (Private)"];
    self.window.title = title;
}

- (void)userContentController:(WKUserContentController*)ucc didReceiveScriptMessage:(WKScriptMessage*)m
{
    if (m.webView != self.chrome || ![m.body isKindOfClass:NSString.class]) return;
    NSDictionary* j = [NSJSONSerialization JSONObjectWithData:[m.body dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
    if (![j isKindOfClass:NSDictionary.class]) return;
    [self command:j[@"op"] arg:j[@"a"]];
}
- (void)command:(NSString*)op arg:(id)a
{
    WKWebView* p = self.cur.view;
    NSString* as = [a isKindOfClass:NSString.class] ? a : @"";
    if ([op isEqual:@"go"]) {
        NSString* u = toUrl(as);
        if (!u) return;
        if (!self.cur) { [self newTab:u focus:YES]; return; }
        if (self.tor && !QSTor.shared.ready) { self.cur.pendingURL = u; [self sync]; return; }
        [p loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:u]]];
        [self.window makeFirstResponder:p];
    } else if ([op isEqual:@"back"]) [p goBack];
    else if ([op isEqual:@"fwd"]) [p goForward];
    else if ([op isEqual:@"reload"]) { if (p.isLoading) [p stopLoading]; else [p reload]; }
    else if ([op isEqual:@"new"]) [self newTab:@"" focus:YES];
    else if ([op isEqual:@"private"]) [[[QSWin alloc] initPrivate:YES tor:NO] newTab:@"" focus:YES];
    else if ([op isEqual:@"tor"]) [NSApp sendAction:NSSelectorFromString(@"newTorWindow:") to:nil from:nil];
    else if ([op isEqual:@"select"]) { NSInteger i = [a integerValue]; if ([a isKindOfClass:NSNumber.class] && i >= 0 && i < (NSInteger)self.tabs.count) [self select:self.tabs[i]]; }
    else if ([op isEqual:@"close"]) { NSInteger i = [a integerValue]; if ([a isKindOfClass:NSNumber.class] && i >= 0 && i < (NSInteger)self.tabs.count) [self close:self.tabs[i]]; }
    else if ([op isEqual:@"engine"]) { for (NSArray* e in ENGINES) if ([e[0] isEqual:as]) { prefs[@"engine"] = as; savePrefs(); refreshAll(); } }
    else if ([op isEqual:@"mode"]) { prefs[@"mode"] = [as isEqual:@"light"] ? @"light" : @"dark"; savePrefs(); refreshAll(); }
    else if ([op isEqual:@"find"]) {
        if (!p) return;
        if (!as.length) [p evaluateJavaScript:@"getSelection().removeAllRanges()" completionHandler:nil];
        else if (@available(macOS 11.0, *)) {
            WKFindConfiguration* fc = [WKFindConfiguration new];
            fc.caseSensitive = NO;
            fc.wraps = YES;
            [p findString:as withConfiguration:fc completionHandler:^(WKFindResult* r) {}];
        }
    } else if ([op isEqual:@"update"]) [NSApp sendAction:NSSelectorFromString(@"checkForUpdates:") to:nil from:nil];
    else if ([op isEqual:@"menu"]) [self overlay:[a boolValue]];
    else if ([op isEqual:@"dismiss"]) [QSExt.shared closePopups];
    else if ([op isEqual:@"ext-click"] && [a isKindOfClass:NSDictionary.class]) [QSExt.shared click:a[@"id"] in:self rect:a[@"rect"]];
    else if ([op isEqual:@"ext-folder"]) [QSExt.shared addFolderFor:self];
    else if ([op isEqual:@"ext-store"]) [QSExt.shared addFromStore:self.cur.url in:self];
    else if ([op isEqual:@"ext-toggle"] && [a isKindOfClass:NSDictionary.class]) [QSExt.shared setEnabled:a[@"id"] on:[a[@"on"] boolValue]];
    else if ([op isEqual:@"ext-remove"]) [QSExt.shared remove:as];
    else if ([op isEqual:@"ext-get"]) [self newTab:@"https://chromewebstore.google.com/" focus:YES];
}

// WKWebExtensionWindow
- (NSArray<id<WKWebExtensionTab>>*)tabsForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return [self.tabs copy]; }
- (id<WKWebExtensionTab>)activeTabForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.cur; }
- (WKWebExtensionWindowType)windowTypeForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return WKWebExtensionWindowTypeNormal; }
- (WKWebExtensionWindowState)windowStateForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4))
{
    if (self.window.isMiniaturized) return WKWebExtensionWindowStateMinimized;
    if (self.window.styleMask & NSWindowStyleMaskFullScreen) return WKWebExtensionWindowStateFullscreen;
    return self.window.isZoomed ? WKWebExtensionWindowStateMaximized : WKWebExtensionWindowStateNormal;
}
- (BOOL)isPrivateForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.priv; }
- (CGRect)frameForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.window.frame; }
- (CGRect)screenFrameForWebExtensionContext:(WKWebExtensionContext*)c API_AVAILABLE(macos(15.4)) { return self.window.screen.frame; }
- (void)focusForWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { [self.window makeKeyAndOrderFront:nil]; h(nil); }
- (void)closeForWebExtensionContext:(WKWebExtensionContext*)c completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4)) { [self.window performClose:nil]; h(nil); }
@end

// ---------------------------------------------------------------- QSTor
@implementation QSTor
+ (instancetype)shared
{
    static QSTor* t;
    if (!t) t = [QSTor new];
    return t;
}
- (void)set:(NSString*)s
{
    self.status = s;
    for (QSWin* w in wins) if (w.tor) [w sync];
}
- (void)start
{
    if (self.task.isRunning) return;
    if (!self.port) {
        int s = socket(AF_INET, SOCK_STREAM, 0);
        struct sockaddr_in a = { 0 };
        a.sin_family = AF_INET;
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        socklen_t len = sizeof(a);
        if (bind(s, (struct sockaddr*)&a, sizeof(a)) == 0 && getsockname(s, (struct sockaddr*)&a, &len) == 0) self.port = ntohs(a.sin_port);
        close(s);
        if (!self.port) self.port = 39150;
    }
    NSString* dir = res(@"tor"), *exe = [dir stringByAppendingPathComponent:@"tor"];
    if (![NSFileManager.defaultManager isExecutableFileAtPath:exe]) { [self set:@"Tor isn't included in this copy of Quicksilver."]; return; }
    NSString* data = [dataDir() stringByAppendingPathComponent:@"tor"];
    [NSFileManager.defaultManager createDirectoryAtPath:data withIntermediateDirectories:YES attributes:@{ NSFilePosixPermissions : @0700 } error:nil];
    NSTask* t = [NSTask new];
    t.executableURL = [NSURL fileURLWithPath:exe];
    t.currentDirectoryURL = [NSURL fileURLWithPath:dir];
    t.arguments = @[ @"--SocksPort", [NSString stringWithFormat:@"%d", self.port], @"--DataDirectory", data, @"--ClientOnly", @"1", @"--AvoidDiskWrites", @"1",
        @"--GeoIPFile", [dir stringByAppendingPathComponent:@"data/geoip"], @"--GeoIPv6File", [dir stringByAppendingPathComponent:@"data/geoip6"],
        @"--Log", @"notice stdout", @"--__OwningControllerProcess", [NSString stringWithFormat:@"%d", NSProcessInfo.processInfo.processIdentifier] ];
    NSPipe* pipe = [NSPipe pipe];
    t.standardOutput = pipe;
    t.standardError = pipe;
    NSMutableString* buf = [NSMutableString string];
    NSRegularExpression* boot = [NSRegularExpression regularExpressionWithPattern:@"Bootstrapped (\\d+)%" options:0 error:nil];
    __weak QSTor* me = self;
    pipe.fileHandleForReading.readabilityHandler = ^(NSFileHandle* h) {
        NSData* d = h.availableData;
        if (!d.length) { h.readabilityHandler = nil; return; }
        NSString* s = [[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding] ?: @"";
        dispatch_async(dispatch_get_main_queue(), ^{
            [buf appendString:s];
            NSRange nl;
            while ((nl = [buf rangeOfString:@"\n"]).location != NSNotFound) {
                NSString* line = [buf substringToIndex:nl.location];
                [buf deleteCharactersInRange:NSMakeRange(0, nl.location + 1)];
                NSTextCheckingResult* m = [boot firstMatchInString:line options:0 range:NSMakeRange(0, line.length)];
                if (!m) continue;
                int pct = [[line substringWithRange:[m rangeAtIndex:1]] intValue];
                if (pct >= 100) [me becameReady];
                else [me set:[NSString stringWithFormat:@"Connecting to Tor… %d%%", pct]];
            }
        });
    };
    t.terminationHandler = ^(NSTask* task) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!me.ready) [me set:@"Tor stopped before it connected."];
            else { me.ready = NO; [me set:@"Tor stopped. Open a new Tor window to reconnect."]; }
        });
    };
    NSError* err = nil;
    if (![t launchAndReturnError:&err]) { [self set:[@"Tor couldn't be started: " stringByAppendingString:err.localizedDescription]]; return; }
    self.task = t;
    [self set:@"Connecting to Tor…"];
}
- (void)becameReady
{
    if (self.ready) return;
    self.ready = YES;
    [self set:@""];
    for (QSWin* w in wins) {
        if (!w.tor) continue;
        for (QSTab* t in w.tabs) {
            if (!t.pendingURL.length) continue;
            [t.view loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:t.pendingURL]]];
        }
        [w sync];
    }
    note(@"tor", @"bootstrapped");
}
@end

// ---------------------------------------------------------------- QSExt
static NSString* extDir(void)
{
    NSString* d = [dataDir() stringByAppendingPathComponent:@"Extensions"];
    [NSFileManager.defaultManager createDirectoryAtPath:d withIntermediateDirectories:YES attributes:nil error:nil];
    return d;
}
static NSString* letters(NSString* hex)
{
    NSMutableString* o = [NSMutableString string];
    for (NSUInteger i = 0; i < 32 && i < hex.length; i++) {
        unichar c = [hex characterAtIndex:i];
        int v = isdigit(c) ? c - '0' : tolower(c) - 'a' + 10;
        [o appendFormat:@"%c", "abcdefghijklmnop"[v & 15]];
    }
    return o;
}
static NSString* idForFolder(NSString* folder)
{
    NSDictionary* m = readJSON([folder stringByAppendingPathComponent:@"manifest.json"]);
    if ([m[@"key"] isKindOfClass:NSString.class]) {
        NSData* k = [[NSData alloc] initWithBase64EncodedString:m[@"key"] options:NSDataBase64DecodingIgnoreUnknownCharacters];
        if (k) return letters(sha256hex(k));
    }
    return letters(sha256hex([folder.lowercaseString dataUsingEncoding:NSUTF8StringEncoding]));
}
static NSData* crxToZip(NSData* b)
{
    if (b.length < 16 || memcmp(b.bytes, "Cr24", 4)) return b;
    const uint8_t* p = b.bytes;
    uint32_t (^u32)(size_t) = ^uint32_t(size_t at) { return p[at] | (p[at + 1] << 8) | (p[at + 2] << 16) | ((uint32_t)p[at + 3] << 24); };
    size_t start = u32(4) == 3 ? 12 + u32(8) : 16 + u32(8) + u32(12);
    return start < b.length ? [b subdataWithRange:NSMakeRange(start, b.length - start)] : nil;
}
static NSArray<NSString*>* permissionLines(NSDictionary* m)
{
    NSMutableArray* lines = [NSMutableArray array];
    BOOL all = NO;
    NSMutableOrderedSet* hosts = [NSMutableOrderedSet orderedSet];
    NSMutableArray* pats = [NSMutableArray array];
    for (NSString* k in @[ @"permissions", @"host_permissions" ]) if ([m[k] isKindOfClass:NSArray.class]) [pats addObjectsFromArray:m[k]];
    for (NSDictionary* cs in [m[@"content_scripts"] isKindOfClass:NSArray.class] ? m[@"content_scripts"] : @[])
        if ([cs isKindOfClass:NSDictionary.class] && [cs[@"matches"] isKindOfClass:NSArray.class]) [pats addObjectsFromArray:cs[@"matches"]];
    for (NSString* s in pats) {
        if (![s isKindOfClass:NSString.class]) continue;
        if ([s isEqual:@"<all_urls>"] || [s hasPrefix:@"*://*/"] || [s hasPrefix:@"http://*/"] || [s hasPrefix:@"https://*/"]) all = YES;
        else if ([s containsString:@"://"]) {
            NSString* h = [[s componentsSeparatedByString:@"://"][1] componentsSeparatedByString:@"/"][0];
            if ([h hasPrefix:@"*."]) h = [h substringFromIndex:2];
            [hosts addObject:h];
        }
    }
    if (all) [lines addObject:@"Read and change all your data on all websites"];
    else if (hosts.count) {
        NSArray* hs = hosts.array;
        NSString* l = [@"Read and change your data on " stringByAppendingString:[[hs subarrayWithRange:NSMakeRange(0, MIN(4, hs.count))] componentsJoinedByString:@", "]];
        if (hs.count > 4) l = [l stringByAppendingFormat:@" and %lu more", (unsigned long)(hs.count - 4)];
        [lines addObject:l];
    }
    NSDictionary* text = @{ @"tabs" : @"Read your browsing history", @"history" : @"Read and change your browsing history", @"bookmarks" : @"Read and change your bookmarks",
        @"cookies" : @"Read and change cookies", @"downloads" : @"Manage your downloads", @"notifications" : @"Display notifications",
        @"clipboardRead" : @"Read data you copy and paste", @"clipboardWrite" : @"Modify data you copy and paste", @"geolocation" : @"Detect your physical location" };
    for (NSString* p in [m[@"permissions"] isKindOfClass:NSArray.class] ? m[@"permissions"] : @[])
        if ([p isKindOfClass:NSString.class] && text[p]) [lines addObject:text[p]];
    return lines;
}
static void alert(NSString* title, NSString* body)
{
    if (selftest) { note([@"alert: " stringByAppendingString:title], body ?: @""); return; }
    NSAlert* a = [NSAlert new];
    a.messageText = title;
    a.informativeText = body ?: @"";
    [a runModal];
}

@implementation QSExt
+ (instancetype)shared
{
    static QSExt* e;
    if (!e) e = [QSExt new];
    return e;
}
+ (BOOL)available
{
    if (@available(macOS 15.4, *)) return YES;
    return NO;
}
- (NSString*)registryFile { return [dataDir() stringByAppendingPathComponent:@"extensions.json"]; }
- (void)saveRegistry { writeJSON([self registryFile], self.registry); }
- (void)start
{
    self.registry = readJSON([self registryFile]);
    if (![self.registry isKindOfClass:NSMutableDictionary.class]) {
        self.registry = [NSMutableDictionary dictionary];
        // extensions added in the Electron builds (2.x)
        for (NSDictionary* x in [prefs[@"extensions"] isKindOfClass:NSArray.class] ? prefs[@"extensions"] : @[]) {
            if (![x isKindOfClass:NSDictionary.class] || ![x[@"path"] isKindOfClass:NSString.class]) continue;
            NSString* f = x[@"path"];
            if (![NSFileManager.defaultManager fileExistsAtPath:[f stringByAppendingPathComponent:@"manifest.json"]]) continue;
            self.registry[idForFolder(f)] = [@{ @"path" : f, @"enabled" : x[@"enabled"] ?: @YES } mutableCopy];
        }
        [self saveRegistry];
    }
    if (@available(macOS 15.4, *)) {
        self.contexts = [NSMutableDictionary dictionary];
        NSUUID* uid = [[NSUUID alloc] initWithUUIDString:@"5A1C0D2E-7B3F-4C8A-9E61-3F0B2D4C6A81"];
        WKWebExtensionControllerConfiguration* cc = [WKWebExtensionControllerConfiguration configurationWithIdentifier:uid];
        self.controller = [[WKWebExtensionController alloc] initWithConfiguration:cc];
        self.controller.delegate = self;
        for (NSString* eid in [self.registry allKeys]) {
            NSDictionary* r = self.registry[eid];
            if ([r[@"enabled"] boolValue]) [self load:eid path:r[@"path"] then:nil];
        }
    }
}
- (void)load:(NSString*)eid path:(NSString*)path then:(void (^)(NSError*))then API_AVAILABLE(macos(15.4))
{
    [WKWebExtension extensionWithResourceBaseURL:[NSURL fileURLWithPath:path isDirectory:YES] completionHandler:^(WKWebExtension* e, NSError* err) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!e) { note([@"load-error:" stringByAppendingString:eid], err.localizedDescription ?: @"failed"); if (then) then(err); return; }
            WKWebExtensionContext* c = [WKWebExtensionContext contextForExtension:e];
            c.uniqueIdentifier = eid;
            c.baseURL = [NSURL URLWithString:[NSString stringWithFormat:@"webkit-extension://%@/", eid]];
            c.inspectable = YES;
            for (WKWebExtensionPermission p in e.requestedPermissions) [c setPermissionStatus:WKWebExtensionContextPermissionStatusGrantedExplicitly forPermission:p];
            for (WKWebExtensionMatchPattern* p in e.allRequestedMatchPatterns) [c setPermissionStatus:WKWebExtensionContextPermissionStatusGrantedExplicitly forMatchPattern:p];
            NSError* le = nil;
            if (![self.controller loadExtensionContext:c error:&le]) { note([@"load-error:" stringByAppendingString:eid], le.localizedDescription ?: @"failed"); if (then) then(le); return; }
            self.contexts[eid] = c;
            note([@"loaded:" stringByAppendingString:eid], e.displayName ?: eid);
            refreshAll();
            if (then) then(nil);
        });
    }];
}
- (NSArray*)listFor:(QSWin*)w
{
    NSMutableArray* out = [NSMutableArray array];
    if (@available(macOS 15.4, *)) {
        for (NSString* eid in self.registry) {
            WKWebExtensionContext* c = self.contexts[eid];
            BOOL on = [self.registry[eid][@"enabled"] boolValue];
            WKWebExtensionAction* a = c ? [c actionForTab:w.cur] : nil;
            NSString* name = c.webExtension.displayName ?: [readJSON([self.registry[eid][@"path"] stringByAppendingPathComponent:@"manifest.json"]) objectForKey:@"name"] ?: eid;
            NSImage* icon = a ? [a iconForSize:NSMakeSize(32, 32)] : [c.webExtension iconForSize:NSMakeSize(32, 32)];
            [out addObject:@{ @"id" : eid, @"name" : name, @"enabled" : @(on && c != nil), @"icon" : pngDataURL(icon, 32), @"badge" : a.badgeText ?: @"", @"color" : @"#d93025",
                @"title" : a.label.length ? a.label : name, @"button" : @YES }];
        }
    }
    [out sortUsingComparator:^NSComparisonResult(NSDictionary* x, NSDictionary* y) { return [x[@"name"] localizedCaseInsensitiveCompare:y[@"name"]]; }];
    return out;
}
- (void)click:(NSString*)eid in:(QSWin*)w rect:(NSDictionary*)r
{
    if (@available(macOS 15.4, *)) {
        WKWebExtensionContext* c = self.contexts[eid];
        if (!c) return;
        if ([r isKindOfClass:NSDictionary.class]) w.popupAnchor = NSMakeRect([r[@"x"] doubleValue], [r[@"y"] doubleValue], [r[@"width"] doubleValue], [r[@"height"] doubleValue]);
        else w.popupAnchor = NSMakeRect(NSWidth(w.chrome.bounds) - 60, 8, 32, 32);
        [c performActionForTab:w.cur];
    }
}
- (void)closePopups
{
    if (@available(macOS 15.4, *)) {
        for (WKWebExtensionContext* c in self.contexts.allValues)
            for (QSWin* w in wins) if (!w.priv && w.cur) { WKWebExtensionAction* a = [c actionForTab:w.cur]; if (a.popupPopover.isShown) [a closePopup]; }
    }
}
- (void)addFolderFor:(QSWin*)w
{
    if (!QSExt.available) { alert(@"Extensions need macOS 15.4 or newer", @"Quicksilver runs Chrome extensions on the system's WebKit, which supports them from macOS 15.4."); return; }
    NSOpenPanel* o = [NSOpenPanel openPanel];
    o.canChooseDirectories = YES;
    o.canChooseFiles = NO;
    o.message = @"Choose the folder that has the extension's manifest.json";
    [o beginSheetModalForWindow:w.window completionHandler:^(NSModalResponse r) {
        if (r == NSModalResponseOK) [self installFolder:o.URL.path silently:NO];
    }];
}
- (void)installFolder:(NSString*)folder silently:(BOOL)quiet
{
    if (@available(macOS 15.4, *)) {
        NSString* f = folder;
        if (![NSFileManager.defaultManager fileExistsAtPath:[f stringByAppendingPathComponent:@"manifest.json"]]) {
            NSMutableArray* inner = [NSMutableArray array];
            for (NSString* n in [NSFileManager.defaultManager contentsOfDirectoryAtPath:f error:nil])
                if ([NSFileManager.defaultManager fileExistsAtPath:[[f stringByAppendingPathComponent:n] stringByAppendingPathComponent:@"manifest.json"]]) [inner addObject:[f stringByAppendingPathComponent:n]];
            if (inner.count != 1) { alert(@"That folder has no manifest.json", @"Pick the folder the extension's manifest.json is in."); return; }
            f = inner[0];
        }
        NSString* eid = idForFolder(f);
        [self unload:eid];
        self.registry[eid] = [@{ @"path" : f, @"enabled" : @YES } mutableCopy];
        [self saveRegistry];
        [self load:eid path:f then:^(NSError* e) { if (e && !quiet) alert(@"The extension couldn't be added", e.localizedDescription); }];
    }
}
- (void)unload:(NSString*)eid
{
    if (@available(macOS 15.4, *)) {
        WKWebExtensionContext* c = self.contexts[eid];
        if (!c) return;
        [self.controller unloadExtensionContext:c error:nil];
        [self.contexts removeObjectForKey:eid];
    }
}
- (void)addFromStore:(NSString*)url in:(QSWin*)w
{
    NSString* eid = storeId(url);
    if (!eid) return;
    if (!QSExt.available) { alert(@"Extensions need macOS 15.4 or newer", @"Quicksilver runs Chrome extensions on the system's WebKit, which supports them from macOS 15.4."); return; }
    BOOL edge = [url containsString:@"microsoftedge"];
    NSString* src = edge ? [NSString stringWithFormat:@"https://edge.microsoft.com/extensionwebstorebase/v1/crx?response=redirect&prodversion=140.0&x=id%%3D%@%%26installsource%%3Dondemand%%26uc", eid]
                         : [NSString stringWithFormat:@"https://clients2.google.com/service/update2/crx?response=redirect&prodversion=140.0.0.0&acceptformat=crx2,crx3&x=id%%3D%@%%26uc", eid];
    [[NSURLSession.sharedSession dataTaskWithURL:[NSURL URLWithString:src] completionHandler:^(NSData* d, NSURLResponse* r, NSError* err) {
        NSInteger status = [r isKindOfClass:NSHTTPURLResponse.class] ? ((NSHTTPURLResponse*)r).statusCode : 0;
        NSData* zip = status == 200 ? crxToZip(d) : nil;
        NSString* tmp = [extDir() stringByAppendingPathComponent:[eid stringByAppendingString:@".new"]];
        BOOL ok = NO;
        if (zip.length) {
            NSString* zf = [NSTemporaryDirectory() stringByAppendingPathComponent:[eid stringByAppendingString:@".zip"]];
            [zip writeToFile:zf atomically:YES];
            [NSFileManager.defaultManager removeItemAtPath:tmp error:nil];
            NSTask* t = [NSTask new];
            t.executableURL = [NSURL fileURLWithPath:@"/usr/bin/ditto"];
            t.arguments = @[ @"-x", @"-k", zf, tmp ];
            if ([t launchAndReturnError:nil]) { [t waitUntilExit]; ok = t.terminationStatus == 0 && [NSFileManager.defaultManager fileExistsAtPath:[tmp stringByAppendingPathComponent:@"manifest.json"]]; }
            [NSFileManager.defaultManager removeItemAtPath:zf error:nil];
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!ok) {
                [NSFileManager.defaultManager removeItemAtPath:tmp error:nil];
                alert(@"The extension couldn't be added", err ? err.localizedDescription : status == 200 ? @"The download isn't an extension package." : [NSString stringWithFormat:@"The store answered %ld.", (long)status]);
                note(@"store-install", @"failed");
                return;
            }
            NSDictionary* m = readJSON([tmp stringByAppendingPathComponent:@"manifest.json"]);
            NSString* name = [m[@"name"] isKindOfClass:NSString.class] ? m[@"name"] : eid;
            if ([name hasPrefix:@"__MSG_"]) {
                NSString* key = [[name substringFromIndex:6] stringByReplacingOccurrencesOfString:@"__" withString:@""].lowercaseString;
                NSString* loc = [m[@"default_locale"] isKindOfClass:NSString.class] ? m[@"default_locale"] : @"en";
                NSDictionary* msgs = readJSON([tmp stringByAppendingPathComponent:[NSString stringWithFormat:@"_locales/%@/messages.json", loc]]);
                for (NSString* k in msgs) if ([k.lowercaseString isEqual:key]) name = msgs[k][@"message"] ?: name;
            }
            NSArray* lines = permissionLines(m);
            if (!selftest) {
                NSAlert* a = [NSAlert new];
                a.messageText = [NSString stringWithFormat:@"Add “%@” to Quicksilver?", name];
                a.informativeText = lines.count ? [@"It can:\n• " stringByAppendingString:[lines componentsJoinedByString:@"\n• "]] : @"It doesn't need any special permissions.";
                [a addButtonWithTitle:@"Add extension"];
                [a addButtonWithTitle:@"Cancel"];
                if ([a runModal] != NSAlertFirstButtonReturn) { [NSFileManager.defaultManager removeItemAtPath:tmp error:nil]; return; }
            }
            NSString* dest = [extDir() stringByAppendingPathComponent:eid];
            [self unload:eid];
            [NSFileManager.defaultManager removeItemAtPath:dest error:nil];
            if (![NSFileManager.defaultManager moveItemAtPath:tmp toPath:dest error:nil]) { alert(@"The extension couldn't be saved", nil); return; }
            self.registry[eid] = [@{ @"path" : dest, @"enabled" : @YES } mutableCopy];
            [self saveRegistry];
            if (@available(macOS 15.4, *)) [self load:eid path:dest then:^(NSError* e) { note(@"store-install", e ? e.localizedDescription : name); }];
        });
    }] resume];
}
- (void)setEnabled:(NSString*)eid on:(BOOL)on
{
    NSMutableDictionary* r = self.registry[eid];
    if (!r) return;
    r[@"enabled"] = @(on);
    [self saveRegistry];
    if (@available(macOS 15.4, *)) {
        if (on && !self.contexts[eid]) [self load:eid path:r[@"path"] then:nil];
        if (!on) [self unload:eid];
    }
    refreshAll();
}
- (void)remove:(NSString*)eid
{
    NSDictionary* r = self.registry[eid];
    if (!r) return;
    if (@available(macOS 15.4, *)) {
        WKWebExtensionContext* c = self.contexts[eid];
        if (c) [self.controller fetchDataRecordOfTypes:WKWebExtensionController.allExtensionDataTypes forExtensionContext:c completionHandler:^(WKWebExtensionDataRecord* rec) {
            if (rec) [self.controller removeDataOfTypes:WKWebExtensionController.allExtensionDataTypes fromDataRecords:@[ rec ] completionHandler:^{}];
        }];
    }
    [self unload:eid];
    NSString* p = r[@"path"];
    if ([p hasPrefix:[extDir() stringByAppendingString:@"/"]]) [NSFileManager.defaultManager removeItemAtPath:p error:nil];
    [self.registry removeObjectForKey:eid];
    [self saveRegistry];
    refreshAll();
}

// WKWebExtensionControllerDelegate
- (NSArray<id<WKWebExtensionWindow>>*)webExtensionController:(WKWebExtensionController*)c openWindowsForExtensionContext:(WKWebExtensionContext*)x API_AVAILABLE(macos(15.4))
{
    NSMutableArray* out = [NSMutableArray array];
    QSWin* f = normalWin();
    if (f) [out addObject:f];
    for (QSWin* w in wins) if (!w.priv && w != f) [out addObject:w];
    return out;
}
- (id<WKWebExtensionWindow>)webExtensionController:(WKWebExtensionController*)c focusedWindowForExtensionContext:(WKWebExtensionContext*)x API_AVAILABLE(macos(15.4)) { return normalWin(); }
- (void)webExtensionController:(WKWebExtensionController*)c openNewTabUsingConfiguration:(WKWebExtensionTabConfiguration*)conf forExtensionContext:(WKWebExtensionContext*)x
             completionHandler:(void (^)(id<WKWebExtensionTab>, NSError*))h API_AVAILABLE(macos(15.4))
{
    QSWin* w = [(id)conf.window isKindOfClass:QSWin.class] ? (QSWin*)conf.window : normalWin();
    if (!w) w = [[QSWin alloc] initPrivate:NO tor:NO];
    h([w newTab:conf.url.absoluteString ?: @"" focus:conf.shouldBeActive], nil);
}
- (void)webExtensionController:(WKWebExtensionController*)c openNewWindowUsingConfiguration:(WKWebExtensionWindowConfiguration*)conf forExtensionContext:(WKWebExtensionContext*)x
             completionHandler:(void (^)(id<WKWebExtensionWindow>, NSError*))h API_AVAILABLE(macos(15.4))
{
    QSWin* w = [[QSWin alloc] initPrivate:NO tor:NO];
    if (!conf.tabURLs.count) [w newTab:@"" focus:YES];
    for (NSURL* u in conf.tabURLs) [w newTab:u.absoluteString focus:w.tabs.count == 0];
    h(w, nil);
}
- (void)webExtensionController:(WKWebExtensionController*)c openOptionsPageForExtensionContext:(WKWebExtensionContext*)x completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4))
{
    QSWin* w = normalWin() ?: [[QSWin alloc] initPrivate:NO tor:NO];
    if (x.optionsPageURL) [w newTab:x.optionsPageURL.absoluteString focus:YES];
    h(nil);
}
- (BOOL)ask:(NSString*)what for:(WKWebExtensionContext*)x API_AVAILABLE(macos(15.4))
{
    if (selftest) return YES;
    NSAlert* a = [NSAlert new];
    a.messageText = [NSString stringWithFormat:@"“%@” wants more access", x.webExtension.displayName ?: @"An extension"];
    a.informativeText = what;
    [a addButtonWithTitle:@"Allow"];
    [a addButtonWithTitle:@"Don't Allow"];
    return [a runModal] == NSAlertFirstButtonReturn;
}
- (void)webExtensionController:(WKWebExtensionController*)c promptForPermissions:(NSSet<WKWebExtensionPermission>*)ps inTab:(id<WKWebExtensionTab>)tab forExtensionContext:(WKWebExtensionContext*)x
             completionHandler:(void (^)(NSSet<WKWebExtensionPermission>*, NSDate*))h API_AVAILABLE(macos(15.4))
{
    h([self ask:[@"It asks for: " stringByAppendingString:[ps.allObjects componentsJoinedByString:@", "]] for:x] ? ps : [NSSet set], nil);
}
- (void)webExtensionController:(WKWebExtensionController*)c promptForPermissionToAccessURLs:(NSSet<NSURL*>*)urls inTab:(id<WKWebExtensionTab>)tab forExtensionContext:(WKWebExtensionContext*)x
             completionHandler:(void (^)(NSSet<NSURL*>*, NSDate*))h API_AVAILABLE(macos(15.4))
{
    NSMutableArray* hosts = [NSMutableArray array];
    for (NSURL* u in urls) if (u.host && ![hosts containsObject:u.host]) [hosts addObject:u.host];
    h([self ask:[@"It wants to read and change your data on " stringByAppendingString:[hosts componentsJoinedByString:@", "]] for:x] ? urls : [NSSet set], nil);
}
- (void)webExtensionController:(WKWebExtensionController*)c promptForPermissionMatchPatterns:(NSSet<WKWebExtensionMatchPattern*>*)ps inTab:(id<WKWebExtensionTab>)tab forExtensionContext:(WKWebExtensionContext*)x
             completionHandler:(void (^)(NSSet<WKWebExtensionMatchPattern*>*, NSDate*))h API_AVAILABLE(macos(15.4))
{
    NSMutableArray* s = [NSMutableArray array];
    for (WKWebExtensionMatchPattern* p in ps) [s addObject:p.string];
    h([self ask:[@"It wants to read and change your data on " stringByAppendingString:[s componentsJoinedByString:@", "]] for:x] ? ps : [NSSet set], nil);
}
- (void)webExtensionController:(WKWebExtensionController*)c didUpdateAction:(WKWebExtensionAction*)a forExtensionContext:(WKWebExtensionContext*)x API_AVAILABLE(macos(15.4)) { refreshAll(); }
- (void)webExtensionController:(WKWebExtensionController*)c presentPopupForAction:(WKWebExtensionAction*)a forExtensionContext:(WKWebExtensionContext*)x completionHandler:(void (^)(NSError*))h API_AVAILABLE(macos(15.4))
{
    QSWin* w = [(id)a.associatedTab isKindOfClass:QSTab.class] ? ((QSTab*)a.associatedTab).win : normalWin();
    NSPopover* p = a.popupPopover;
    if (!w || !p) { h([NSError errorWithDomain:@"Quicksilver" code:1 userInfo:@{ NSLocalizedDescriptionKey : @"No window for the popup" }]); return; }
    p.behavior = NSPopoverBehaviorTransient;
    [p showRelativeToRect:w.popupAnchor ofView:w.chrome preferredEdge:NSRectEdgeMaxY];
    note(@"popup", x.uniqueIdentifier);
    h(nil);
}
@end

// ---------------------------------------------------------------- updates
static BOOL newer(NSString* a, NSString* b)
{
    NSArray* (^parts)(NSString*) = ^(NSString* s) {
        NSMutableArray* o = [NSMutableArray array];
        for (NSString* p in [s componentsSeparatedByCharactersInSet:NSCharacterSet.decimalDigitCharacterSet.invertedSet]) if (p.length) [o addObject:@(p.integerValue)];
        return o;
    };
    NSArray *x = parts(a), *y = parts(b);
    for (NSUInteger i = 0; i < MAX(x.count, y.count); i++) {
        NSInteger u = i < x.count ? [x[i] integerValue] : 0, v = i < y.count ? [y[i] integerValue] : 0;
        if (u != v) return u > v;
    }
    return NO;
}
static void checkUpdates(BOOL manual)
{
    double now = NSDate.date.timeIntervalSince1970 * 1000;
    if (!manual && now - [prefs[@"updateChecked"] doubleValue] < 86400000) return;
    prefs[@"updateChecked"] = @(now);
    savePrefs();
    void (^fail)(NSString*) = ^(NSString* why) {
        if (manual) dispatch_async(dispatch_get_main_queue(), ^{ alert(@"Quicksilver couldn't update", why); });
    };
    NSMutableURLRequest* rq = [NSMutableURLRequest requestWithURL:[NSURL URLWithString:RELEASE_API]];
    [rq setValue:@"application/vnd.github+json" forHTTPHeaderField:@"Accept"];
    [[NSURLSession.sharedSession dataTaskWithRequest:rq completionHandler:^(NSData* d, NSURLResponse* r, NSError* e) {
        NSInteger status = [r isKindOfClass:NSHTTPURLResponse.class] ? ((NSHTTPURLResponse*)r).statusCode : 0;
        if (e || status != 200) return fail(e ? e.localizedDescription : [NSString stringWithFormat:@"GitHub answered %ld", (long)status]);
        NSDictionary* j = [NSJSONSerialization JSONObjectWithData:d options:0 error:nil];
        NSString* v = [[j[@"tag_name"] description] stringByReplacingOccurrencesOfString:@"v" withString:@"" options:NSAnchoredSearch range:NSMakeRange(0, [[j[@"tag_name"] description] length])];
        NSString* have = @QS_VERSION;
#if defined(__arm64__)
        NSString* name = @"Quicksilver-macOS-AppleSilicon.dmg";
#else
        NSString* name = @"Quicksilver-macOS-Intel.dmg";
#endif
        NSDictionary* asset = nil;
        for (NSDictionary* a in j[@"assets"]) if ([a[@"name"] isEqual:name]) asset = a;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!newer(v, have)) { if (manual) alert([NSString stringWithFormat:@"Quicksilver %@ is the newest version.", have], nil); return; }
            NSAlert* a = [NSAlert new];
            a.messageText = [NSString stringWithFormat:@"Quicksilver %@ is out", v];
            a.informativeText = [NSString stringWithFormat:@"You have %@. %@", have, asset ? @"When it has downloaded, the disk image opens: drag Quicksilver into Applications." : @"Get it from the download page."];
            [a addButtonWithTitle:asset ? @"Update now" : @"Open download page"];
            [a addButtonWithTitle:@"Later"];
            if ([a runModal] != NSAlertFirstButtonReturn) return;
            if (!asset) { [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:RELEASE_PAGE]]; return; }
            NSString* sha = [[asset[@"digest"] description] stringByReplacingOccurrencesOfString:@"sha256:" withString:@""];
            if (sha.length != 64) { alert(@"Quicksilver couldn't update", @"GitHub didn't list a checksum for the download, so it wasn't used."); return; }
            [[NSURLSession.sharedSession dataTaskWithURL:[NSURL URLWithString:asset[@"browser_download_url"]] completionHandler:^(NSData* b, NSURLResponse* r2, NSError* e2) {
                if (!b || e2) return fail(e2.localizedDescription ?: @"The download failed.");
                if ((long long)b.length != [asset[@"size"] longLongValue] || ![sha256hex(b) isEqual:sha.lowercaseString]) return fail(@"The download doesn't match the release's checksum, so it wasn't used.");
                NSString* file = [NSTemporaryDirectory() stringByAppendingPathComponent:name];
                [b writeToFile:file atomically:YES];
                dispatch_async(dispatch_get_main_queue(), ^{ [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:file]]; });
            }] resume];
        });
    }] resume];
}

// ---------------------------------------------------------------- self-test
static void stWrite(void)
{
    [NSFileManager.defaultManager createDirectoryAtPath:selftestOut withIntermediateDirectories:YES attributes:nil error:nil];
    NSData* d = [NSJSONSerialization dataWithJSONObject:results options:NSJSONWritingPrettyPrinted error:nil];
    [d writeToFile:[selftestOut stringByAppendingPathComponent:@"results.json"] atomically:YES];
}
static void after(double s, dispatch_block_t b) { dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(s * NSEC_PER_SEC)), dispatch_get_main_queue(), b); }
static void waitFor(BOOL (^cond)(void), double secs, void (^then)(BOOL))
{
    if (cond()) return then(YES);
    if (secs <= 0) return then(NO);
    after(0.25, ^{ waitFor(cond, secs - 0.25, then); });
}
static void evalJS(WKWebView* v, NSString* expr, void (^then)(id))
{
    NSString* js = [NSString stringWithFormat:@"JSON.stringify((() => { try { return %@; } catch (e) { return 'error: ' + e.message; } })())", expr];
    [v evaluateJavaScript:js completionHandler:^(id r, NSError* e) {
        id o = [r isKindOfClass:NSString.class] ? [NSJSONSerialization JSONObjectWithData:[r dataUsingEncoding:NSUTF8StringEncoding] options:NSJSONReadingFragmentsAllowed error:nil] : nil;
        then(o ?: (e ? [@"error: " stringByAppendingString:e.localizedDescription] : [NSNull null]));
    }];
}
static void snap(WKWebView* v, void (^then)(NSImage*))
{
    [v takeSnapshotWithConfiguration:nil completionHandler:^(NSImage* img, NSError* e) { then(img); }];
}
static void savePNG(NSImage* img, NSString* name)
{
    if (!img) return;
    CGImageRef cg = [img CGImageForProposedRect:NULL context:nil hints:nil];
    if (!cg) return;
    NSBitmapImageRep* rep = [[NSBitmapImageRep alloc] initWithCGImage:cg];
    [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}] writeToFile:[selftestOut stringByAppendingPathComponent:[name stringByAppendingString:@".png"]] atomically:YES];
}
static void shot(QSWin* w, NSString* name, dispatch_block_t then)
{
    snap(w.chrome, ^(NSImage* base) {
        if (!w.cur) { savePNG(base, name); then(); return; }
        snap(w.cur.view, ^(NSImage* page) {
            NSSize s = w.chrome.bounds.size;
            NSImage* out = [[NSImage alloc] initWithSize:s];
            [out lockFocus];
            [base drawInRect:NSMakeRect(0, 0, s.width, s.height)];
            [page drawInRect:NSMakeRect(SIDEBAR, 0, s.width - SIDEBAR, s.height - TOOLBAR)];
            [out unlockFocus];
            savePNG(out, name);
            then();
        });
    });
}
static void stLoad(QSTab* t, NSString* url) { [t.view loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:url]]]; }
typedef void (^Step)(dispatch_block_t next);
static void chain(NSArray<Step>* steps, NSUInteger i)
{
    stWrite();
    if (i >= steps.count) { results[@"finished"] = @YES; stWrite(); [NSApp terminate:nil]; return; }
    steps[i](^{ chain(steps, i + 1); });
}
static void selftestStart(void)
{
    results[@"version"] = @QS_VERSION;
    results[@"macos"] = NSProcessInfo.processInfo.operatingSystemVersionString;
    results[@"extensionsAvailable"] = @(QSExt.available);
    after(12 * 60, ^{ results[@"timeout"] = @YES; stWrite(); exit(3); });
    QSWin* w = wins.firstObject;
    [w.window setFrame:NSMakeRect(0, 0, 1280, 860) display:YES];
    NSMutableArray<Step>* steps = [NSMutableArray array];
    BOOL (^idle)(QSTab*) = ^BOOL(QSTab* t) { return !t.view.isLoading && t.view.URL != nil; };

    [steps addObject:^(dispatch_block_t next) {
        QSTab* t = w.cur;
        stLoad(t, @"https://example.com/");
        after(0.5, ^{ waitFor(^{ return idle(t); }, 30, ^(BOOL ok) {
            evalJS(t.view, @"[document.title, location.href, document.querySelector('h1') && document.querySelector('h1').textContent]", ^(id v) {
                results[@"example"] = v;
                shot(w, @"1-example", next);
            });
        }); });
    }];
    [steps addObject:^(dispatch_block_t next) {
        evalJS(w.cur.view, @"({ mse: typeof MediaSource !== 'undefined', mseH264: typeof MediaSource !== 'undefined' && MediaSource.isTypeSupported('video/mp4; codecs=\"avc1.42E01E, mp4a.40.2\"'), "
                            "mmsH264: typeof ManagedMediaSource !== 'undefined' && ManagedMediaSource.isTypeSupported('video/mp4; codecs=\"avc1.42E01E\"'), "
                            "mp4: document.createElement('video').canPlayType('video/mp4; codecs=\"avc1.42E01E\"'), webgl: !!document.createElement('canvas').getContext('webgl'), "
                            "webgl2: !!document.createElement('canvas').getContext('webgl2'), rtc: typeof RTCPeerConnection !== 'undefined', ua: navigator.userAgent })", ^(id v) {
            results[@"capabilities"] = v;
            next();
        });
    }];
    [steps addObject:^(dispatch_block_t next) {
        NSString* js = @"const r = {}; for (const u of ['https://www.google-analytics.com/analytics.js', 'https://www.iana.org/favicon.ico']) { try { await fetch(u, { mode: 'no-cors', cache: 'no-store' }); r[u] = 'loaded'; } catch (e) { r[u] = 'blocked'; } } return r;";
        [w.cur.view callAsyncJavaScript:js arguments:nil inFrame:nil inContentWorld:WKContentWorld.pageWorld completionHandler:^(id r, NSError* e) {
            results[@"blocker"] = r ?: (e.localizedDescription ?: [NSNull null]);
            next();
        }];
    }];
    NSString* testExt = NSProcessInfo.processInfo.environment[@"QS_TEST_EXT"];
    if (testExt.length && QSExt.available) {
        [steps addObject:^(dispatch_block_t next) {
            [QSExt.shared installFolder:testExt silently:YES];
            NSString* eid = idForFolder(testExt);
            results[@"extId"] = eid;
            waitFor(^{ for (NSDictionary* x in [QSExt.shared listFor:w]) if ([x[@"id"] isEqual:eid] && [x[@"enabled"] boolValue]) return YES; return NO; }, 30, ^(BOOL ok) {
                results[@"extLoaded"] = @(ok);
                results[@"extList"] = [QSExt.shared listFor:w];
                if (!ok) return next();
                QSTab* t = w.cur;
                stLoad(t, @"https://example.com/?ext");
                after(0.5, ^{ waitFor(^{ return idle(t); }, 30, ^(BOOL ok2) {
                    after(3, ^{
                        evalJS(t.view, @"({ attr: document.documentElement.dataset.qsTest || null, reply: document.documentElement.dataset.qsReply || null, stored: document.documentElement.dataset.qsStored || null, "
                                        "leaked: typeof window.__qsTestIsolated !== 'undefined', chromeInPage: typeof chrome !== 'undefined' && !!(chrome.runtime && chrome.runtime.id) })", ^(id v) {
                            results[@"extContent"] = v;
                            shot(w, @"2-extension-content", ^{
                                [QSExt.shared click:eid in:w rect:@{ @"x" : @(NSWidth(w.chrome.bounds) - 60), @"y" : @8, @"width" : @32, @"height" : @32 }];
                                after(3, ^{
                                    if (@available(macOS 15.4, *)) {
                                        WKWebExtensionAction* a = [QSExt.shared.contexts[eid] actionForTab:w.cur];
                                        results[@"extPopupOpen"] = @(a.popupPopover.isShown);
                                        if (a.popupWebView) {
                                            evalJS(a.popupWebView, @"document.getElementById('out') && document.getElementById('out').textContent", ^(id pv) {
                                                results[@"extPopupText"] = pv;
                                                snap(a.popupWebView, ^(NSImage* img) { savePNG(img, @"3-extension-popup"); [a closePopup]; next(); });
                                            });
                                            return;
                                        }
                                    }
                                    next();
                                });
                            });
                        });
                    });
                }); });
            });
        }];
    }
    if (QSExt.available) {
        [steps addObject:^(dispatch_block_t next) {
            NSString* eid = @"ddkjiahejlhfcafbddmgiahcphecmpfh";
            [QSExt.shared addFromStore:[@"https://chromewebstore.google.com/detail/" stringByAppendingString:eid] in:w];
            waitFor(^{ for (NSDictionary* x in [QSExt.shared listFor:w]) if ([x[@"id"] isEqual:eid] && [x[@"enabled"] boolValue]) return YES; return NO; }, 90, ^(BOOL ok) {
                results[@"storeInstall"] = @(ok);
                if (!ok) return next();
                QSTab* t = w.cur;
                stLoad(t, @"https://example.com/?store");
                after(0.5, ^{ waitFor(^{ return idle(t); }, 30, ^(BOOL ok2) { after(2, ^{ shot(w, @"4-store-extension", next); }); }); });
            });
        }];
    }
    [steps addObject:^(dispatch_block_t next) {
        QSTab* t = w.cur;
        stLoad(t, @"https://check.torproject.org/api/ip");
        after(0.5, ^{ waitFor(^{ return idle(t); }, 30, ^(BOOL ok) {
            evalJS(t.view, @"JSON.parse(document.body.innerText)", ^(id v) { results[@"normalWindowCheck"] = v; next(); });
        }); });
    }];
    [steps addObject:^(dispatch_block_t next) {
        if (@available(macOS 14.0, *)) {
            [QSTor.shared start];
            QSWin* tw = [[QSWin alloc] initPrivate:YES tor:YES];
            QSTab* t = [tw newTab:@"https://check.torproject.org/api/ip" focus:YES];
            waitFor(^{ return QSTor.shared.ready; }, 240, ^(BOOL ready) {
                results[@"torReady"] = @(ready);
                results[@"torStatus"] = QSTor.shared.status ?: @"";
                if (!ready) return shot(tw, @"5-tor", next);
                after(1, ^{ waitFor(^BOOL{ return idle(t) && [t.url containsString:@"torproject"]; }, 60, ^(BOOL ok) {
                    evalJS(t.view, @"JSON.parse(document.body.innerText)", ^(id v) {
                        results[@"torCheck"] = v;
                        stLoad(t, @"https://check.torproject.org/");
                        after(0.5, ^{ waitFor(^{ return idle(t); }, 60, ^(BOOL ok2) { after(1.5, ^{ shot(tw, @"5-tor", next); }); }); });
                    });
                }); });
            });
        } else { results[@"torReady"] = @"needs macOS 14"; next(); }
    }];
    after(1.5, ^{ chain(steps, 0); });
}

// ---------------------------------------------------------------- app
@interface QSApp : NSObject <NSApplicationDelegate, NSMenuItemValidation>
@end
@implementation QSApp
- (QSWin*)win { return focusedWin(); }
- (void)newTab:(id)s { QSWin* w = self.win; if (w) [w newTab:@"" focus:YES]; else [[[QSWin alloc] initPrivate:NO tor:NO] newTab:@"" focus:YES]; }
- (void)newWindow:(id)s { [[[QSWin alloc] initPrivate:NO tor:NO] newTab:@"" focus:YES]; }
- (void)newPrivateWindow:(id)s { [[[QSWin alloc] initPrivate:YES tor:NO] newTab:@"" focus:YES]; }
- (void)newTorWindow:(id)s
{
    if (@available(macOS 14.0, *)) {
        [QSTor.shared start];
        [[[QSWin alloc] initPrivate:YES tor:YES] newTab:@"" focus:YES];
    } else alert(@"Tor windows need macOS 14 or newer", @"Older versions of macOS can't send a single window's traffic through a proxy. Private windows still work.");
}
- (void)closeTab:(id)s { QSWin* w = self.win; if (w.cur) [w close:w.cur]; else [NSApp.keyWindow performClose:nil]; }
- (void)openLocation:(id)s { QSWin* w = self.win; if (!w) return; [w.window makeFirstResponder:w.chrome]; [w emit:@"focus-url" data:nil]; }
- (void)findInPage:(id)s { QSWin* w = self.win; if (!w) return; [w.window makeFirstResponder:w.chrome]; [w emit:@"find" data:nil]; }
- (void)showExtensions:(id)s { QSWin* w = self.win; if (!w || w.priv) return; [w.window makeFirstResponder:w.chrome]; [w emit:@"ext-panel" data:nil]; }
- (void)reloadPage:(id)s { [self.win.cur.view reload]; }
- (void)goBack:(id)s { [self.win.cur.view goBack]; }
- (void)goForward:(id)s { [self.win.cur.view goForward]; }
- (void)zoomIn:(id)s { WKWebView* v = self.win.cur.view; v.pageZoom = MIN(5, v.pageZoom * 1.1); }
- (void)zoomOut:(id)s { WKWebView* v = self.win.cur.view; v.pageZoom = MAX(0.25, v.pageZoom / 1.1); }
- (void)zoomReset:(id)s { self.win.cur.view.pageZoom = 1; }
- (void)nextTab:(id)s { QSWin* w = self.win; NSUInteger n = w.tabs.count; if (n) [w select:w.tabs[([w.tabs indexOfObject:w.cur] + 1) % n]]; }
- (void)prevTab:(id)s { QSWin* w = self.win; NSUInteger n = w.tabs.count; if (n) [w select:w.tabs[([w.tabs indexOfObject:w.cur] + n - 1) % n]]; }
- (void)checkForUpdates:(id)s { checkUpdates(YES); }
- (BOOL)validateMenuItem:(NSMenuItem*)m { return YES; }

static NSMenuItem* item(NSMenu* m, NSString* title, SEL a, NSString* key, NSEventModifierFlags mods)
{
    NSMenuItem* i = [m addItemWithTitle:title action:a keyEquivalent:key ?: @""];
    if (mods) i.keyEquivalentModifierMask = mods;
    return i;
}
- (void)buildMenu
{
    NSMenu* bar = [NSMenu new];
    NSEventModifierFlags C = NSEventModifierFlagCommand, S = NSEventModifierFlagShift, O = NSEventModifierFlagOption, K = NSEventModifierFlagControl;
    NSMenu* app = [[NSMenu alloc] initWithTitle:@"Quicksilver"];
    item(app, @"About Quicksilver", @selector(orderFrontStandardAboutPanel:), nil, 0);
    item(app, @"Check for Updates…", @selector(checkForUpdates:), nil, 0);
    [app addItem:NSMenuItem.separatorItem];
    item(app, @"Hide Quicksilver", @selector(hide:), @"h", C);
    item(app, @"Hide Others", @selector(hideOtherApplications:), @"h", C | O);
    item(app, @"Show All", @selector(unhideAllApplications:), nil, 0);
    [app addItem:NSMenuItem.separatorItem];
    item(app, @"Quit Quicksilver", @selector(terminate:), @"q", C);
    NSMenu* file = [[NSMenu alloc] initWithTitle:@"File"];
    item(file, @"New Tab", @selector(newTab:), @"t", C);
    item(file, @"New Window", @selector(newWindow:), @"n", C);
    item(file, @"New Private Window", @selector(newPrivateWindow:), @"n", C | S);
    item(file, @"New Private Window with Tor", @selector(newTorWindow:), @"n", C | O);
    item(file, @"Open Location…", @selector(openLocation:), @"l", C);
    [file addItem:NSMenuItem.separatorItem];
    item(file, @"Close Tab", @selector(closeTab:), @"w", C);
    item(file, @"Close Window", @selector(performClose:), @"w", C | S);
    NSMenu* edit = [[NSMenu alloc] initWithTitle:@"Edit"];
    item(edit, @"Undo", NSSelectorFromString(@"undo:"), @"z", C);
    item(edit, @"Redo", NSSelectorFromString(@"redo:"), @"z", C | S);
    [edit addItem:NSMenuItem.separatorItem];
    item(edit, @"Cut", @selector(cut:), @"x", C);
    item(edit, @"Copy", @selector(copy:), @"c", C);
    item(edit, @"Paste", @selector(paste:), @"v", C);
    item(edit, @"Select All", @selector(selectAll:), @"a", C);
    [edit addItem:NSMenuItem.separatorItem];
    item(edit, @"Find…", @selector(findInPage:), @"f", C);
    NSMenu* view = [[NSMenu alloc] initWithTitle:@"View"];
    item(view, @"Reload Page", @selector(reloadPage:), @"r", C);
    [view addItem:NSMenuItem.separatorItem];
    item(view, @"Zoom In", @selector(zoomIn:), @"=", C);
    item(view, @"Zoom Out", @selector(zoomOut:), @"-", C);
    item(view, @"Actual Size", @selector(zoomReset:), @"0", C);
    [view addItem:NSMenuItem.separatorItem];
    item(view, @"Extensions", @selector(showExtensions:), @"e", C | S);
    item(view, @"Enter Full Screen", @selector(toggleFullScreen:), @"f", C | K);
    NSMenu* hist = [[NSMenu alloc] initWithTitle:@"History"];
    item(hist, @"Back", @selector(goBack:), @"[", C);
    item(hist, @"Forward", @selector(goForward:), @"]", C);
    NSMenu* win = [[NSMenu alloc] initWithTitle:@"Window"];
    item(win, @"Minimize", @selector(performMiniaturize:), @"m", C);
    item(win, @"Zoom", @selector(performZoom:), nil, 0);
    [win addItem:NSMenuItem.separatorItem];
    item(win, @"Show Next Tab", @selector(nextTab:), @"\t", K);
    item(win, @"Show Previous Tab", @selector(prevTab:), @"\t", K | S);
    for (NSMenu* m in @[ app, file, edit, view, hist, win ]) {
        NSMenuItem* top = [bar addItemWithTitle:m.title action:nil keyEquivalent:@""];
        top.submenu = m;
    }
    NSApp.mainMenu = bar;
    NSApp.windowsMenu = win;
}
- (void)applicationDidFinishLaunching:(NSNotification*)n
{
    [self buildMenu];
    NSString* rules = nil;
    NSArray* list = readJSON(res(@"ui/blocklist.json"));
    NSMutableArray* r = [NSMutableArray array];
    for (NSString* h in list) {
        NSString* host = [h componentsSeparatedByString:@"/"][0];
        NSString* esc = [NSRegularExpression escapedPatternForString:host];
        [r addObject:@{ @"trigger" : @{ @"url-filter" : [NSString stringWithFormat:@"^[a-z]+://([^/]+\\.)?%@[:/]", esc], @"load-type" : @[ @"third-party" ] }, @"action" : @{ @"type" : @"block" } }];
    }
    rules = jsonText(r);
    [QSExt.shared start];
    [WKContentRuleListStore.defaultStore compileContentRuleListForIdentifier:@"quicksilver-blocker" encodedContentRuleList:rules completionHandler:^(WKContentRuleList* l, NSError* e) {
        blocker = l;
        note(@"blocker", l ? @"compiled" : (e.localizedDescription ?: @"failed"));
        NSMutableArray* urls = [NSMutableArray array];
        NSArray* args = NSProcessInfo.processInfo.arguments;
        for (NSUInteger i = 1; i < args.count; i++) {
            if ([args[i] isEqual:@"--selftest"]) { i++; continue; }
            if ([args[i] hasPrefix:@"-"]) { i++; continue; }
            NSString* u = toUrl(args[i]);
            if (u) [urls addObject:u];
        }
        if (!wins.count) {
            QSWin* w = [[QSWin alloc] initPrivate:NO tor:NO];
            if (!urls.count) [w newTab:@"" focus:YES];
            for (NSString* u in urls) [w newTab:u focus:YES];
        }
        [NSApp activateIgnoringOtherApps:YES];
        if (selftest) selftestStart();
        else after(20, ^{ checkUpdates(NO); });
    }];
}
- (void)application:(NSApplication*)app openURLs:(NSArray<NSURL*>*)urls
{
    QSWin* w = normalWin() ?: [[QSWin alloc] initPrivate:NO tor:NO];
    for (NSURL* u in urls) [w newTab:u.absoluteString focus:YES];
}
- (BOOL)applicationShouldHandleReopen:(NSApplication*)a hasVisibleWindows:(BOOL)v
{
    if (!wins.count) [self newWindow:nil];
    return YES;
}
- (void)applicationWillTerminate:(NSNotification*)n { if (QSTor.shared.task.isRunning) [QSTor.shared.task terminate]; }
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)a { return NO; }
@end

int main(int argc, const char** argv)
{
    @autoreleasepool {
        // DONT FUCKING DELETE THIS
        // DONT FUCKING DELETE THIS
        // DONT FUCKING DELETE THIS
        if (![NSFileManager.defaultManager fileExistsAtPath:res(@"ui/orange.png")]) {
            [NSApplication sharedApplication];
            NSAlert* a = [NSAlert new];
            a.messageText = @"Quicksilver";
            a.informativeText = @"orange.png is missing";
            [a runModal];
            return 1;
        }
        // DONT FUCKING DELETE THIS
        // DONT FUCKING DELETE THIS
        // DONT FUCKING DELETE THIS
        wins = [NSMutableArray array];
        results = [NSMutableDictionary dictionary];
        ENGINES = @[ @[ @"Google", @"https://www.google.com/search?q=" ], @[ @"Bing", @"https://www.bing.com/search?q=" ], @[ @"DuckDuckGo", @"https://duckduckgo.com/?q=" ],
            @[ @"Brave Search", @"https://search.brave.com/search?q=" ], @[ @"Ecosia", @"https://www.ecosia.org/search?q=" ] ];
        NEWTAB = [NSURL fileURLWithPath:res(@"ui/newtab.html")].absoluteString;
        prefs = readJSON([dataDir() stringByAppendingPathComponent:@"prefs.json"]);
        if (![prefs isKindOfClass:NSMutableDictionary.class]) prefs = [NSMutableDictionary dictionary];
        if (!prefs[@"engine"]) prefs[@"engine"] = @"Google";
        if (!prefs[@"mode"]) prefs[@"mode"] = @"dark";
        if (!prefs[@"accent"]) prefs[@"accent"] = @"#8fb39b";
        NSArray* args = NSProcessInfo.processInfo.arguments;
        NSUInteger at = [args indexOfObject:@"--selftest"];
        if (at != NSNotFound && at + 1 < args.count) { selftest = YES; selftestOut = args[at + 1]; }
        NSApplication* app = [NSApplication sharedApplication];
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        QSApp* d = [QSApp new];
        app.delegate = d;
        [app run];
    }
    return 0;
}
