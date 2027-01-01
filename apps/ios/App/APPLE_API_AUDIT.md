# App Apple API and Swift 6 review

Reviewed 2026-11-19 for the iOS 26 / Swift 6 App target. Scope is every Swift source
under `App/`, excluding `Tests/` and `Package.swift`. Repeated calls to the same
overload are consolidated below; the file index identifies all uses. Package
sources were read only to check the App's imports, visibility and isolation.

The five existing `NavigationLink` corrections in `HomeScreen.swift` are retained.
`NavigationLink(destination:label:)` with `Label(_:systemImage:)` is documented;
the previous title-plus-system-image destination initializer is not. No additional
definite compile error was found, and no additional Swift changes were made.

This is a documentation and source review, **not an iOS SDK build**. This Linux
host has Swift 6.2 but no Xcode or Apple SDK. Apple’s live documentation includes
newer SDK changes; entries marked **example** have supporting Apple examples but
could not be verified against an exact iOS 26 declaration online. These limits
are carried into the risk list instead of prompting speculative API changes.

## File index

| File                             | Apple framework calls and wrappers (all occurrences, consolidated by overload)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `HexApp.swift`                   | `WindowGroup`, `preferredColorScheme`, `task`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `HomeScreen.swift`               | `State(wrappedValue:)`, `AppStorage` Bool, `NavigationStack`, `List`, the destination/label `NavigationLink` builder, `Label`, `Form`, `navigationTitle`, `Image(systemName:)`, `accessibilityLabel`, identifiable `ForEach`, `VStack`, `Text` String, `HStack`, `lineLimit`, `Spacer`, `font`, `task`; Foundation URLs, UUID conversion, receipt and file-manager access                                                                                                                                                                                                                                                                                                                                           |
| `DebugMenu.swift`                | `State(wrappedValue:)`, `State()` for optional model, Bool and String `AppStorage`, `ZStack`, `Text` literal and String, `padding()` and scalar padding, flexible `frame`, `HStack`, material `background(_:in:)`, `Capsule`, `onLongPressGesture`, `accessibilityHint`, `Spacer`, both `Button` initializers, `Image(systemName:)`, `accessibilityLabel`, `task`, `id`, two-argument `onChange`, `sheet`, `Form`, `Toggle`, `presentationDetents`, `NavigationStack`, `Section`, keyed `ForEach`, `Picker` literal and String, `Binding(get:set:)`, `tag`, title `NavigationLink`, `navigationTitle`, single-URL `fileImporter`, `UTType.folder`; Foundation receipt, defaults, security scope and copy operations |
| `CameraScreen.swift`             | `Environment` key path, `State(initialValue:)`, `State(wrappedValue:)`, `ZStack`, `ignoresSafeArea`, `allowsHitTesting`, `VStack`, `Text` literal, View/Text `font`, edge `padding`, `HStack`, `Font.system`, fixed `frame`, color `background(_:in:)`, `Color.opacity`, `Circle`, `Button(action:label:)`, `Image(systemName:)`, `foregroundStyle`, `accessibilityLabel`, `disabled`, `contentShape`, `gesture`, `DragGesture`, `onChanged`, `onEnded`, `accessibilityAddTraits`, `accessibilityValue`, `accessibilityAction`, `buttonStyle`, two-argument `onChange`, `onDisappear`                                                                                                                               |
| `ARCameraView.swift`             | `ARWorldTrackingConfiguration.isSupported`, inherited `supportsFrameSemantics`, `ARView(frame:cameraMode:automaticallyConfigureSession:)`, `UIView.addGestureRecognizer`, inherited `UITapGestureRecognizer(target:action:)`, `AVCaptureDevice.requestAccess(for:)` async, `ARWorldTrackingConfiguration()`, `ARSession.run`, `UIGestureRecognizer.location(in:)`, `ARSession.pause`; representable and session delegate witnesses listed below                                                                                                                                                                                                                                                                     |
| `CameraActions.swift`            | `ARFrame.displayTransform(for:viewportSize:)`, `CGAffineTransform.inverted()`; UIKit bounds/window/scene/orientation and ARFrame properties; Foundation UUID and uptime                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `ScenePerception.swift`          | No direct calls to the seven requested Apple frameworks; only package adapters and Swift concurrency                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `SharedSessionRecorder.swift`    | `CLLocationManager()`, request/start/stop location, both location delegate witnesses; `AVAssetWriter`, `AVAssetWriterInput`, `AVAssetWriterInputPixelBufferAdaptor`, `canAdd`, `add`, `startWriting`, `startSession`, pixel-buffer `append`, `markAsFinished`, callback `finishWriting`, `cancelWriting`; `CMTime` and all Core Video functions below; Foundation files, UUID, Data and formatted String                                                                                                                                                                                                                                                                                                            |
| `Support/BackgroundWriter.swift` | No direct calls to the seven requested frameworks; Foundation `NSLock`, `withLock`, `Data.write`, `URL.appendingPathComponent`; Swift tasks and continuations                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `Support/LocalCaptures.swift`    | No direct calls to the seven requested frameworks; Foundation file existence/enumeration and URL operations                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `Support/PieceProviders.swift`   | No direct calls to the seven requested frameworks; Foundation URL/defaults/bundle operations; Swift detached tasks, streams and cancellation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |

There are no `.toolbar`, NotificationCenter observation, or DispatchQueue callback
registrations in this scope. `.main` sets the AR session's delegate queue.

## SwiftUI signatures

The API column names the actual labels, including arguments omitted through
defaults. Linked Apple symbol pages or examples were inspected using web search
and Apple’s Markdown documentation. Builder content types are inferred by SwiftUI.

| Call / exact label set                                                           | Matching declaration or constraint                                                      | Apple documentation / result                                                                                                                                                                                                                                                 |
| -------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `WindowGroup(content:)`                                                          | Content builder returning a View                                                        | [WindowGroup](https://developer.apple.com/documentation/swiftui/windowgroup); listed legacy initializer, exact symbol page unavailable                                                                                                                                       |
| `NavigationStack(root:)`                                                         | `init(root: () -> Root)`                                                                | [NavigationStack](https://developer.apple.com/documentation/swiftui/navigationstack)                                                                                                                                                                                         |
| `List(content:)`                                                                 | `init(content: () -> Content)`                                                          | [List](https://developer.apple.com/documentation/swiftui/list)                                                                                                                                                                                                               |
| `NavigationLink(destination:label:)`                                             | Two content-builder closures                                                            | [Initializer](<https://developer.apple.com/documentation/swiftui/navigationlink/init(destination:label:)>); retained fix                                                                                                                                                     |
| `NavigationLink(_:destination:)`                                                 | Localized title key and destination builder                                             | [Initializer](<https://developer.apple.com/documentation/swiftui/navigationlink/init(_:destination:)>)                                                                                                                                                                       |
| `Label(_:systemImage:)`                                                          | Title and String symbol name; Text/Image label                                          | [Initializer](<https://developer.apple.com/documentation/swiftui/label/init(_:systemimage:)>)                                                                                                                                                                                |
| `Form(content:)`                                                                 | `init(@ContentBuilder content: () -> Content)`                                          | [Initializer](<https://developer.apple.com/documentation/swiftui/form/init(content:)>)                                                                                                                                                                                       |
| `Section(_:content:)`                                                            | Localized title key and content builder                                                 | [Initializer](<https://developer.apple.com/documentation/swiftui/section/init(_:content:)>)                                                                                                                                                                                  |
| `Text(_:)` / `Text(_:tableName:bundle:comment:)`                                 | String content; localized literals with default table/bundle/comment                    | [Text](https://developer.apple.com/documentation/swiftui/text); String versus literal dispatch documented, exact String overload page unavailable                                                                                                                            |
| `Image(systemName:)`                                                             | `init(systemName: String)`                                                              | [Initializer](<https://developer.apple.com/documentation/swiftui/image/init(systemname:)>)                                                                                                                                                                                   |
| `ForEach(_:content:)`                                                            | Identifiable elements in a random-access collection; View builder                       | [ForEach](https://developer.apple.com/documentation/swiftui/foreach), [Apple example](https://developer.apple.com/videos/play/wwdc2024/10150/); **example**, live symbol page selects a MapContent overload                                                                  |
| `ForEach(_:id:content:)`                                                         | Key path to Hashable ID; arrays of tuples, Strings and enums                            | [Apple HStack example](https://developer.apple.com/documentation/swiftui/hstack); **example**, live symbol page selects a MapContent overload                                                                                                                                |
| `VStack(alignment:spacing:content:)`                                             | Alignment defaults to center, spacing to nil                                            | [Initializer](<https://developer.apple.com/documentation/swiftui/vstack/init(alignment:spacing:content:)>)                                                                                                                                                                   |
| `HStack(alignment:spacing:content:)`                                             | Alignment defaults to center, spacing to nil                                            | [Initializer](<https://developer.apple.com/documentation/swiftui/hstack/init(alignment:spacing:content:)>)                                                                                                                                                                   |
| `ZStack(alignment:content:)`                                                     | Alignment defaults to center                                                            | [Initializer](<https://developer.apple.com/documentation/swiftui/zstack/init(alignment:content:)>)                                                                                                                                                                           |
| `Spacer(minLength:)`                                                             | Optional CGFloat defaults to nil                                                        | [Initializer](<https://developer.apple.com/documentation/swiftui/spacer/init(minlength:)>)                                                                                                                                                                                   |
| `Button(action:label:)`                                                          | Main-actor action, custom View builder                                                  | [Initializer](<https://developer.apple.com/documentation/swiftui/button/init(action:label:)>)                                                                                                                                                                                |
| `Button(_:action:)`                                                              | Title, main-actor action                                                                | [Initializer](<https://developer.apple.com/documentation/swiftui/button/init(_:action:)>)                                                                                                                                                                                    |
| `Toggle(_:isOn:)`                                                                | Title, `Binding<Bool>`                                                                  | [Initializer](<https://developer.apple.com/documentation/swiftui/toggle/init(_:ison:)>)                                                                                                                                                                                      |
| `Picker(_:selection:content:)`                                                   | StringProtocol title, Binding to Hashable selection, View builder                       | [String initializer](<https://developer.apple.com/documentation/swiftui/picker/init(_:selection:content:)-5njtq>), [literal example](https://developer.apple.com/documentation/swiftui/picker)                                                                               |
| `Binding(get:set:)`                                                              | Getter `() -> Value`, setter `(Value) -> Void`; current docs preserve closure isolation | [Initializer](<https://developer.apple.com/documentation/swiftui/binding/init(get:set:)>)                                                                                                                                                                                    |
| `Capsule(style:)`                                                                | Rounded corner style defaults to continuous                                             | [Initializer](<https://developer.apple.com/documentation/swiftui/capsule/init(style:)>)                                                                                                                                                                                      |
| `Circle()`                                                                       | Parameterless initializer                                                               | [Circle](https://developer.apple.com/documentation/swiftui/circle)                                                                                                                                                                                                           |
| `DragGesture(minimumDistance:coordinateSpace:)`                                  | CGFloat distance, default local coordinate space                                        | [Initializer](<https://developer.apple.com/documentation/swiftui/draggesture/init(minimumdistance:coordinatespace:)>)                                                                                                                                                        |
| `State(wrappedValue:)`, `State(initialValue:)`, `State()`                        | Unconstrained Value; parameterless form accepts nil-literal types                       | [Wrapped value](<https://developer.apple.com/documentation/swiftui/state/init(wrappedvalue:)>), [initial value](<https://developer.apple.com/documentation/swiftui/state/init(initialvalue:)>), [optional](<https://developer.apple.com/documentation/swiftui/state/init()>) |
| `AppStorage(wrappedValue:_:store:)` Bool                                         | Bool default, String key, optional defaults store                                       | [Bool initializer](<https://developer.apple.com/documentation/swiftui/appstorage/init(wrappedvalue:_:store:)-v58d>)                                                                                                                                                          |
| `AppStorage(wrappedValue:_:store:)` String                                       | String default, String key, optional defaults store                                     | [String initializer](<https://developer.apple.com/documentation/swiftui/appstorage/init(wrappedvalue:_:store:)-1f5o6>)                                                                                                                                                       |
| `Environment(_:)`                                                                | `KeyPath<EnvironmentValues, Value>`                                                     | [Initializer](<https://developer.apple.com/documentation/swiftui/environment/init(_:)>)                                                                                                                                                                                      |
| `preferredColorScheme(_:)`                                                       | Optional ColorScheme                                                                    | [Modifier](<https://developer.apple.com/documentation/swiftui/view/preferredcolorscheme(_:)>)                                                                                                                                                                                |
| `task(priority:_:)`                                                              | Default priority, escaping isolated async Void action                                   | [Current task page](<https://developer.apple.com/documentation/swiftui/view/task(name:priority:file:line:_:)>); documentation now adds default name/file/line parameters; exact 26.2 declaration requires SDK                                                                |
| `navigationTitle(_:)`                                                            | Localized title                                                                         | [Modifier](<https://developer.apple.com/documentation/swiftui/view/navigationtitle(_:)>)                                                                                                                                                                                     |
| `font(_:)` on View and Text                                                      | Optional Font; Text has a Text-returning overload                                       | [View modifier](<https://developer.apple.com/documentation/swiftui/view/font(_:)>), [Text](https://developer.apple.com/documentation/swiftui/text)                                                                                                                           |
| `Font.system(size:weight:design:)`                                               | CGFloat size; omitted weight/design default                                             | [Factory](<https://developer.apple.com/documentation/swiftui/font/system(size:weight:design:)>)                                                                                                                                                                              |
| `lineLimit(_:)`                                                                  | Optional Int, accepting `1`                                                             | [Int overload](<https://developer.apple.com/documentation/swiftui/view/linelimit(_:)-513mb>)                                                                                                                                                                                 |
| `padding(_:)` scalar                                                             | CGFloat all-edge padding                                                                | [Apple layout example](https://developer.apple.com/documentation/swiftui/building-layouts-with-stack-views); **example**, unsuffixed padding page selects EdgeInsets                                                                                                         |
| `padding(_:_:)`, including `padding()`                                           | Edge.Set defaults to all; optional CGFloat defaults to nil                              | [Modifier](<https://developer.apple.com/documentation/swiftui/view/padding(_:_:)>)                                                                                                                                                                                           |
| `frame(width:height:alignment:)`                                                 | Optional CGFloat dimensions, center alignment default                                   | [Modifier](<https://developer.apple.com/documentation/swiftui/view/frame(width:height:alignment:)>)                                                                                                                                                                          |
| `frame(minWidth:idealWidth:maxWidth:minHeight:idealHeight:maxHeight:alignment:)` | Optional dimension constraints, center alignment default                                | [Modifier](<https://developer.apple.com/documentation/swiftui/view/frame(minwidth:idealwidth:maxwidth:minheight:idealheight:maxheight:alignment:)>)                                                                                                                          |
| `background(_:in:fillStyle:)`                                                    | ShapeStyle, InsettableShape, default FillStyle                                          | [Modifier](<https://developer.apple.com/documentation/swiftui/view/background(_:in:fillstyle:)>); Color/Circle and Material/Capsule satisfy constraints                                                                                                                      |
| `Color.opacity(_:)`                                                              | Double to Color                                                                         | [Method](<https://developer.apple.com/documentation/swiftui/color/opacity(_:)>)                                                                                                                                                                                              |
| `foregroundStyle(_:)`                                                            | ShapeStyle, including Color.red                                                         | [Modifier](<https://developer.apple.com/documentation/swiftui/view/foregroundstyle(_:)>)                                                                                                                                                                                     |
| `ignoresSafeArea(_:edges:)`                                                      | Defaults: all regions and all edges                                                     | [Modifier](<https://developer.apple.com/documentation/swiftui/view/ignoressafearea(_:edges:)>)                                                                                                                                                                               |
| `allowsHitTesting(_:)`                                                           | Bool                                                                                    | [Modifier](<https://developer.apple.com/documentation/swiftui/view/allowshittesting(_:)>)                                                                                                                                                                                    |
| `contentShape(_:eoFill:)`                                                        | Shape, Bool defaults to false                                                           | [Modifier](<https://developer.apple.com/documentation/swiftui/view/contentshape(_:eofill:)>)                                                                                                                                                                                 |
| `gesture(_:including:)`                                                          | Gesture, mask defaults to all                                                           | [Modifier](<https://developer.apple.com/documentation/swiftui/view/gesture(_:including:)>)                                                                                                                                                                                   |
| `onChanged(_:)`                                                                  | Escaping `(Gesture.Value) -> Void`                                                      | [Method](<https://developer.apple.com/documentation/swiftui/gesture/onchanged(_:)>)                                                                                                                                                                                          |
| `onEnded(_:)`                                                                    | Escaping `(Gesture.Value) -> Void`                                                      | [Method](<https://developer.apple.com/documentation/swiftui/gesture/onended(_:)>)                                                                                                                                                                                            |
| `buttonStyle(_:)`                                                                | ButtonStyle or PrimitiveButtonStyle; `.plain` is supported                              | [Modifier](<https://developer.apple.com/documentation/swiftui/view/buttonstyle(_:)>)                                                                                                                                                                                         |
| `disabled(_:)`                                                                   | Bool                                                                                    | [Modifier](<https://developer.apple.com/documentation/swiftui/view/disabled(_:)>)                                                                                                                                                                                            |
| `onLongPressGesture(minimumDuration:maximumDistance:perform:onPressingChanged:)` | Duration/distance defaults, action, optional pressing callback                          | [Modifier](<https://developer.apple.com/documentation/swiftui/view/onlongpressgesture(minimumduration:maximumdistance:perform:onpressingchanged:)>)                                                                                                                          |
| `accessibilityLabel(_:)`                                                         | Textual label                                                                           | [Modifier](<https://developer.apple.com/documentation/swiftui/view/accessibilitylabel(_:)>)                                                                                                                                                                                  |
| `accessibilityHint(_:)`                                                          | Textual hint                                                                            | [Modifier](<https://developer.apple.com/documentation/swiftui/view/accessibilityhint(_:)>)                                                                                                                                                                                   |
| `accessibilityValue(_:)`                                                         | Textual value                                                                           | [Modifier](<https://developer.apple.com/documentation/swiftui/view/accessibilityvalue(_:)>)                                                                                                                                                                                  |
| `accessibilityAddTraits(_:)`                                                     | AccessibilityTraits including isButton                                                  | [Modifier](<https://developer.apple.com/documentation/swiftui/view/accessibilityaddtraits(_:)>)                                                                                                                                                                              |
| `accessibilityAction(_:_:)`                                                      | Kind defaults to default; escaping Void handler                                         | [Modifier](<https://developer.apple.com/documentation/swiftui/view/accessibilityaction(_:_:)>); the single trailing closure is valid                                                                                                                                         |
| `onChange(of:initial:_:)`                                                        | Equatable value, initial defaults false, `(V, V) -> Void`                               | [Two-value overload](<https://developer.apple.com/documentation/swiftui/view/onchange(of:initial:_:)-4psgg>)                                                                                                                                                                 |
| `onDisappear(perform:)`                                                          | Optional Void closure                                                                   | [Modifier](<https://developer.apple.com/documentation/swiftui/view/ondisappear(perform:)>)                                                                                                                                                                                   |
| `id(_:)`                                                                         | Hashable identity; UUID qualifies                                                       | [Modifier](<https://developer.apple.com/documentation/swiftui/view/id(_:)>)                                                                                                                                                                                                  |
| `tag(_:includeOptional:)`                                                        | Hashable value; optional tagging defaults true                                          | [Modifier](<https://developer.apple.com/documentation/swiftui/view/tag(_:includeoptional:)>)                                                                                                                                                                                 |
| `sheet(isPresented:onDismiss:content:)`                                          | Binding Bool, optional dismiss callback default nil, View builder                       | [Modifier](<https://developer.apple.com/documentation/swiftui/view/sheet(ispresented:ondismiss:content:)>)                                                                                                                                                                   |
| `presentationDetents(_:)`                                                        | Set of PresentationDetent; medium is supported                                          | [Modifier](<https://developer.apple.com/documentation/swiftui/view/presentationdetents(_:)>)                                                                                                                                                                                 |
| `fileImporter(isPresented:allowedContentTypes:onCompletion:)`                    | Binding Bool, array of UTType, `Result<URL, Error>` callback                            | [Modifier](<https://developer.apple.com/documentation/swiftui/view/fileimporter(ispresented:allowedcontenttypes:oncompletion:)>); no multiple-selection argument, so result is one URL                                                                                       |
| `UTType.folder`                                                                  | Static UTType property                                                                  | [Property](https://developer.apple.com/documentation/uniformtypeidentifiers/uttype-swift.struct/folder)                                                                                                                                                                      |

## UIKit, RealityKit, ARKit, AVFoundation and Core Location

| Call / witness                                                                                             | Signature check                                                 | Apple documentation / result                                                                                                                                                                                                        |
| ---------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ARView(frame:cameraMode:automaticallyConfigureSession:)`                                                  | CGRect, CameraMode, Bool; MainActor                             | [Initializer](<https://developer.apple.com/documentation/realitykit/arview/init(frame:cameramode:automaticallyconfiguresession:)>)                                                                                                  |
| `UITapGestureRecognizer(target:action:)`                                                                   | Inherited designated initializer: Any? target, Selector? action | [UIGestureRecognizer initializer](<https://developer.apple.com/documentation/uikit/uigesturerecognizer/init(target:action:)>)                                                                                                       |
| `addGestureRecognizer(_:)`                                                                                 | UIGestureRecognizer                                             | [UIView method](<https://developer.apple.com/documentation/uikit/uiview/addgesturerecognizer(_:)>)                                                                                                                                  |
| `location(in:)`                                                                                            | Optional UIView to CGPoint                                      | [Recognizer method](<https://developer.apple.com/documentation/uikit/uigesturerecognizer/location(in:)>)                                                                                                                            |
| `makeUIView(context:)`, `updateUIView(_:context:)`, `makeCoordinator()`, `dismantleUIView(_:coordinator:)` | ARView and Coordinator associated types; dismantle is static    | [UIViewRepresentable](https://developer.apple.com/documentation/swiftui/uiviewrepresentable)                                                                                                                                        |
| `ARWorldTrackingConfiguration()`                                                                           | Default configuration construction                              | [Configuration](https://developer.apple.com/documentation/arkit/arworldtrackingconfiguration), [Apple construction example](https://developer.apple.com/documentation/arkit/visualizing-and-interacting-with-a-reconstructed-scene) |
| `isSupported`, `supportsFrameSemantics(_:)`                                                                | Inherited Bool property and class method taking FrameSemantics  | [Configuration](https://developer.apple.com/documentation/arkit/arworldtrackingconfiguration), [method](<https://developer.apple.com/documentation/arkit/arconfiguration/supportsframesemantics(_:)>)                               |
| `ARSession.run(_:options:)`                                                                                | ARConfiguration, default empty RunOptions                       | [Method](<https://developer.apple.com/documentation/arkit/arsession/run(_:options:)>)                                                                                                                                               |
| `ARSession.pause()`                                                                                        | No arguments                                                    | [Method](<https://developer.apple.com/documentation/arkit/arsession/pause()>)                                                                                                                                                       |
| `session(_:didUpdate:)`                                                                                    | ARSession, ARFrame (not the anchors overload)                   | [Delegate method](<https://developer.apple.com/documentation/arkit/arsessiondelegate/session(_:didupdate:)-9v2kw>)                                                                                                                  |
| `sessionWasInterrupted(_:)`                                                                                | ARSession                                                       | [Observer method](<https://developer.apple.com/documentation/arkit/arsessionobserver/sessionwasinterrupted(_:)>)                                                                                                                    |
| `sessionInterruptionEnded(_:)`                                                                             | ARSession                                                       | [Observer method](<https://developer.apple.com/documentation/arkit/arsessionobserver/sessioninterruptionended(_:)>)                                                                                                                 |
| `session(_:didFailWithError:)`                                                                             | ARSession, Error                                                | [Observer method](<https://developer.apple.com/documentation/arkit/arsessionobserver/session(_:didfailwitherror:)>)                                                                                                                 |
| `ARFrame.displayTransform(for:viewportSize:)`                                                              | UIInterfaceOrientation, CGSize to CGAffineTransform             | [Apple example with identical call](https://developer.apple.com/documentation/arkit/tracking-and-visualizing-faces); **example**, current symbol documentation exposes a newer viewRotationAngle overload                           |
| `AVCaptureDevice.requestAccess(for:)`                                                                      | Async AVMediaType to Bool                                       | [Callback and async declarations](<https://developer.apple.com/documentation/avfoundation/avcapturedevice/requestaccess(for:completionhandler:)>)                                                                                   |
| `AVAssetWriter(outputURL:fileType:)`                                                                       | URL, AVFileType, throws                                         | [Initializer](<https://developer.apple.com/documentation/avfoundation/avassetwriter/init(outputurl:filetype:)>)                                                                                                                     |
| `AVAssetWriterInput(mediaType:outputSettings:)`                                                            | AVMediaType, optional String/Any dictionary                     | [Initializer](<https://developer.apple.com/documentation/avfoundation/avassetwriterinput/init(mediatype:outputsettings:)>)                                                                                                          |
| `AVAssetWriterInputPixelBufferAdaptor(assetWriterInput:sourcePixelBufferAttributes:)`                      | Writer input, optional attributes                               | [Initializer](<https://developer.apple.com/documentation/avfoundation/avassetwriterinputpixelbufferadaptor/init(assetwriterinput:sourcepixelbufferattributes:)>)                                                                    |
| `AVAssetWriter.canAdd(_:)`                                                                                 | AVAssetWriterInput to Bool                                      | [Method](<https://developer.apple.com/documentation/avfoundation/avassetwriter/canadd(_:)-6al7j>)                                                                                                                                   |
| `AVAssetWriter.add(_:)`                                                                                    | AVAssetWriterInput                                              | [Writer input methods](https://developer.apple.com/documentation/avfoundation/avassetwriter)                                                                                                                                        |
| `startWriting()`                                                                                           | Bool return                                                     | [Method](<https://developer.apple.com/documentation/avfoundation/avassetwriter/startwriting()>)                                                                                                                                     |
| `startSession(atSourceTime:)`                                                                              | CMTime                                                          | [Method](<https://developer.apple.com/documentation/avfoundation/avassetwriter/startsession(atsourcetime:)>)                                                                                                                        |
| `append(_:withPresentationTime:)`                                                                          | CVPixelBuffer, CMTime to Bool                                   | [Adaptor method](<https://developer.apple.com/documentation/avfoundation/avassetwriterinputpixelbufferadaptor/append(_:withpresentationtime:)>)                                                                                     |
| `markAsFinished()`                                                                                         | No arguments                                                    | [Input method](<https://developer.apple.com/documentation/avfoundation/avassetwriterinput/markasfinished()>)                                                                                                                        |
| `finishWriting(completionHandler:)`                                                                        | Escaping Sendable Void callback                                 | [Writer method](<https://developer.apple.com/documentation/avfoundation/avassetwriter/finishwriting(completionhandler:)>); existing continuation bridge selects callback overload                                                   |
| `cancelWriting()`                                                                                          | No arguments                                                    | [Writer method](<https://developer.apple.com/documentation/avfoundation/avassetwriter/cancelwriting()>)                                                                                                                             |
| `CLLocationManager()`                                                                                      | Default construction; created on MainActor                      | [Manager](https://developer.apple.com/documentation/corelocation/cllocationmanager)                                                                                                                                                 |
| `requestWhenInUseAuthorization()`                                                                          | No arguments                                                    | [Method](<https://developer.apple.com/documentation/corelocation/cllocationmanager/requestwheninuseauthorization()>)                                                                                                                |
| `startUpdatingLocation()`                                                                                  | No arguments                                                    | [Method](<https://developer.apple.com/documentation/corelocation/cllocationmanager/startupdatinglocation()>)                                                                                                                        |
| `stopUpdatingLocation()`                                                                                   | No arguments                                                    | [Method](<https://developer.apple.com/documentation/corelocation/cllocationmanager/stopupdatinglocation()>)                                                                                                                         |
| `locationManager(_:didUpdateLocations:)`                                                                   | CLLocationManager, array of CLLocation                          | [Delegate method](<https://developer.apple.com/documentation/corelocation/cllocationmanagerdelegate/locationmanager(_:didupdatelocations:)>)                                                                                        |
| `locationManager(_:didFailWithError:)`                                                                     | CLLocationManager, Error                                        | [Delegate method](<https://developer.apple.com/documentation/corelocation/cllocationmanagerdelegate/locationmanager(_:didfailwitherror:)>)                                                                                          |

Property access also checked in source: `ARView.session`, UIView bounds/window,
UIWindow.windowScene, UIWindowScene.interfaceOrientation, session delegate and
delegateQueue, configuration frameSemantics/worldAlignment, ARFrame camera,
timestamp, capturedImage, sceneDepth and smoothedSceneDepth, ARCamera trackingState,
transform and intrinsics, ARDepthData depthMap/confidenceMap, writer status,
input expectsMediaDataInRealTime/mediaTimeScale/isReadyForMoreMediaData, and
CLLocation timestamp/coordinate/altitude/horizontalAccuracy/verticalAccuracy.
Their use remains in synchronous MainActor code. No RealityKit entities are
constructed directly by the App; the overlay module owns them.

## Additional imported APIs

These cover the media-buffer calls and Foundation calls outside the seven requested
frameworks. Swift standard-library constructors, collection methods, pointer
operations, Task and AsyncStream are language/library APIs rather than Apple SDK
framework calls.

| Calls                                                                                                         | Apple documentation                                                                                                                                                                                                                                                                                            |
| ------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CMTime(seconds:preferredTimescale:)`                                                                         | [Initializer](<https://developer.apple.com/documentation/coremedia/cmtime/init(seconds:preferredtimescale:)>)                                                                                                                                                                                                  |
| `CVPixelBufferGetWidth(_:)`, `CVPixelBufferGetHeight(_:)`                                                     | [Width](<https://developer.apple.com/documentation/corevideo/cvpixelbuffergetwidth(_:)>), [height](<https://developer.apple.com/documentation/corevideo/cvpixelbuffergetheight(_:)>)                                                                                                                           |
| `CVPixelBufferGetPixelFormatType(_:)`, `CVPixelBufferGetBytesPerRow(_:)`                                      | [Format](<https://developer.apple.com/documentation/corevideo/cvpixelbuffergetpixelformattype(_:)>), [stride](<https://developer.apple.com/documentation/corevideo/cvpixelbuffergetbytesperrow(_:)>)                                                                                                           |
| `CVPixelBufferLockBaseAddress(_:_:)`, `CVPixelBufferUnlockBaseAddress(_:_:)`                                  | [Lock](<https://developer.apple.com/documentation/corevideo/cvpixelbufferlockbaseaddress(_:_:)>), [unlock](<https://developer.apple.com/documentation/corevideo/cvpixelbufferunlockbaseaddress(_:_:)>)                                                                                                         |
| `CVPixelBufferGetBaseAddress(_:)`                                                                             | [Pointer](<https://developer.apple.com/documentation/corevideo/cvpixelbuffergetbaseaddress(_:)>)                                                                                                                                                                                                               |
| `URL(fileURLWithPath:)`, `URL(string:)`                                                                       | [File URL](<https://developer.apple.com/documentation/foundation/url/init(fileurlwithpath:)>), [string URL](<https://developer.apple.com/documentation/foundation/url/init(string:)>)                                                                                                                          |
| `appendingPathComponent(_:)`, `deletingLastPathComponent()`, `deleteLastPathComponent()`                      | [Append](<https://developer.apple.com/documentation/foundation/url/appendingpathcomponent(_:)>), [deleting](<https://developer.apple.com/documentation/foundation/url/deletinglastpathcomponent()>), [mutating deletion](<https://developer.apple.com/documentation/foundation/url/deletelastpathcomponent()>) |
| `startAccessingSecurityScopedResource()`, `stopAccessingSecurityScopedResource()`                             | [Start](<https://developer.apple.com/documentation/foundation/url/startaccessingsecurityscopedresource()>), [stop](<https://developer.apple.com/documentation/foundation/url/stopaccessingsecurityscopedresource()>)                                                                                           |
| `UUID()`, `UUID(uuidString:)`                                                                                 | [New UUID](<https://developer.apple.com/documentation/foundation/uuid/init()>), [parsing](<https://developer.apple.com/documentation/foundation/uuid/init(uuidstring:)>)                                                                                                                                       |
| `FileManager.urls(for:in:)`                                                                                   | [Method](<https://developer.apple.com/documentation/foundation/filemanager/urls(for:in:)>)                                                                                                                                                                                                                     |
| `createDirectory(at:withIntermediateDirectories:attributes:)` (attributes defaults nil), `copyItem(at:to:)`   | [Create](<https://developer.apple.com/documentation/foundation/filemanager/createdirectory(at:withintermediatedirectories:attributes:)>), [copy](<https://developer.apple.com/documentation/foundation/filemanager/copyitem(at:to:)>)                                                                          |
| `contentsOfDirectory(at:includingPropertiesForKeys:options:)` (options defaults empty), `fileExists(atPath:)` | [List](<https://developer.apple.com/documentation/foundation/filemanager/contentsofdirectory(at:includingpropertiesforkeys:options:)>), [exists](<https://developer.apple.com/documentation/foundation/filemanager/fileexists(atpath:)>)                                                                       |
| `UserDefaults.register(defaults:)`, `string(forKey:)`, `set(_:forKey:)`                                       | [Register](<https://developer.apple.com/documentation/foundation/userdefaults/register(defaults:)>), [read](<https://developer.apple.com/documentation/foundation/userdefaults/string(forkey:)>), [UserDefaults](https://developer.apple.com/documentation/foundation/userdefaults)                            |
| `Bundle.object(forInfoDictionaryKey:)`                                                                        | [Method](<https://developer.apple.com/documentation/foundation/bundle/object(forinfodictionarykey:)>)                                                                                                                                                                                                          |
| `NSLock()`, `withLock(_:)`                                                                                    | [Lock](https://developer.apple.com/documentation/foundation/nslock), [synchronous closure](<https://developer.apple.com/documentation/foundation/nslocking/withlock(_:)>)                                                                                                                                      |
| `Data(capacity:)`, `append(contentsOf:)`, `append(_:count:)`, `write(to:options:)`                            | [Data](https://developer.apple.com/documentation/foundation/data), [pointer append](<https://developer.apple.com/documentation/foundation/data/append(_:count:)>), [write](<https://developer.apple.com/documentation/foundation/data/write(to:options:)>); capacity/sequence symbol pages unavailable         |
| `CGAffineTransform.inverted()`, `String(format:_:)`, `utsname()`, `uname(_:)`                                 | Additional imported calls inventoried; exact Apple declarations were not retrievable in this review. Existing identical transform use is present in [Apple’s rendering example](https://developer.apple.com/videos/play/wwdc2021/10075/).                                                                      |

## Swift 6 isolation review

| File / boundary                  | Finding                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `HexApp.swift`                   | App protocol isolates the UI entry point; the SwiftUI task is created from its UI context and accesses a MainActor singleton. No detached UI access.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `HomeScreen.swift`               | Views are MainActor. `State` accepts arbitrary Value: the registry can be a retained non-Observable reference because it is not being used for observation. Other State values are value types. Storage does not require making the registry unchecked Sendable.                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `DebugMenu.swift`                | Views and registry are MainActor. Probe Tasks inherit that actor. Picker Binding closures are formed there. `fileImporter` takes an escaping callback without a Sendable requirement, so it does not impose a nonisolated callback; the closure can retain its inferred main-actor context. Its Result is a single URL. No explicit actor hop or multi-URL conversion is warranted.                                                                                                                                                                                                                                                                                                                                         |
| `CameraScreen.swift`             | CameraModel is already MainActor and Observable. All State initialization, gestures, actions and scene lifecycle closures originate in the isolated view.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `ARCameraView.swift`             | All representable lifecycle methods and coordinator state are MainActor. `@preconcurrency ARSessionDelegate` supplies the compatibility boundary, and `delegateQueue = .main` supplies the runtime guarantee. The permission Task is explicitly MainActor; awaiting a Bool does not transfer the ARView to a background callback. [Queue documentation](https://developer.apple.com/documentation/arkit/arsession/delegatequeue).                                                                                                                                                                                                                                                                                           |
| `CameraActions.swift`            | CameraModel and every ordinary Task it creates are MainActor. Router and perception protocols are Sendable; their request/results are Sendable values or streams. Voice and overlay protocols are MainActor. Detached buffer copying captures only the existing immutable FrameTransfer wrapper, marked unchecked Sendable, and returns a Sendable FrameSnapshot. Neither ARView nor CameraModel enters that detached closure.                                                                                                                                                                                                                                                                                              |
| `ScenePerception.swift`          | SceneQuerying requires Sendable; stored PerceptionServing also requires Sendable. All cross-actor snapshots, plans and selections satisfy that contract. No UIKit or ARSession object is stored.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `SharedSessionRecorder.swift`    | Recorder and CLLocationManager construction are MainActor. The preconcurrency location delegate is compatible with Core Location's documented creation-thread run loop delivery. Startup Task inherits MainActor. Disk writer is an actor, packet is Sendable, and the background write closure captures that actor only. Finalization Task is explicitly MainActor; its AVFoundation Sendable callback captures only CheckedContinuation, not video, recorder, or other mutable state. [Location delivery](https://developer.apple.com/documentation/corelocation/cllocationmanagerdelegate), [writer callback](<https://developer.apple.com/documentation/avfoundation/avassetwriter/finishwriting(completionhandler:)>). |
| `Support/BackgroundWriter.swift` | Sendable owner captures itself in a Task safely. All access to its existing nonisolated(unsafe) State is under NSLock. Worker is an actor; jobs and write closure are Sendable. Continuations leave the lock before being resumed. Disk actor's detached factory captures only URL/String and returns an actor; non-Sendable CaptureBundleWriter remains confined to that actor.                                                                                                                                                                                                                                                                                                                                            |
| `Support/LocalCaptures.swift`    | URL and UploadState are Sendable; no callbacks or tasks.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `Support/PieceProviders.swift`   | Registries, factories, probes, preferences and CameraProviders are MainActor. FixtureCaptureSource is a Sendable value; detached replay captures its URL and a Sendable stream continuation. Termination captures only the Sendable task handle. FixtureReplay in the existing working tree is Sendable. ServiceConfiguration contains only Sendable values.                                                                                                                                                                                                                                                                                                                                                                |

Static-state check: `ARCameraView.supportsDevice` is computed, not stored mutable
state. `PieceRegistry.options` is a MainActor static let. There are no other App
static stored properties. No additional unchecked conformances, unsafe isolation
annotations, preconcurrency imports or weakened compiler settings were added.

## Package access review

All imported symbols the App uses are public, including constructors invoked with
omitted default arguments. Protocol requirements and enum cases are public through
their public declaration. Mutable properties used by the App have public setters.

| Module       | App-facing construction / access checked in package source                                                                                                                                                                                                                                                                                                             |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ARAnswer     | `AnswerPresentation()` and reset/receive/entities/isUnavailable; `HighlightMask.project` and mutable pixels; `EntityCard(entity:close:)`; `RealityAnswerOverlay(view:)`, updateCamera/pin and AnswerOverlaySink requirements; `FakeOverlaySink()`; `ARAnswerDebugScreen()`                                                                                             |
| Capture      | `CaptureFrame(index:timestamp:transform:intrinsics:imageWidth:imageHeight:trackingState:depth:smoothedDepth:)`; `DepthReference(file:confidence:width:height:)`; `CaptureLocation(timestamp:latitude:longitude:altitudeM:horizontalAccuracyM:verticalAccuracyM:)`; `CaptureBundleWriter(directory:device:)`, safeName/append/appendLocation/finish; CaptureError cases |
| Cloud        | `CloudAnswerer(baseURL:writeToken:)`; `FakeDeepAnswering.yardSmall()`                                                                                                                                                                                                                                                                                                  |
| EntitySchema | Entity, `AskRequest(id:question:)`, AskEvent cases and entity values flowing through streams                                                                                                                                                                                                                                                                           |
| Globe        | `GlobeRoute(siteID:scanID:)`; `GlobeView(source:route:webBaseURL:)`; `GlobeDebugView()`; `CesiumGlobeSession.shared`; GlobeImplementation defaultValue/allCases/rawValue; GlobeDataSource.sites; `FakeGlobeDataSource()`; `APIGlobeDataSource(baseURL:)`                                                                                                               |
| LiveSplat    | `LiveSplatPreference.shared`, init(store:), LiveSplatPreferenceStore; `DefaultLiveSplatRenderer(preference:)`, preference/ingest/trackingUnavailable and renderer protocol; `FakeLiveSplat(preference:)`; `FakeFrameSource.plane(frameCount:)` and next; `LiveSplatView(renderer:)`; `LiveSplatToggle(preference:)`; `LiveSplatSettingsRow(preference:)`               |
| Perception   | `FrameSnapshot(frame:)`; `ImagePoint(x:y:)`; SceneSelection/SubjectMask members; `PerceptionScene(segmenter:instances:identifier:)` and PerceptionServing requirements; `RuntimeSegmenter()`, `VisionSegmenter()`, `VisionIdentifier()`, `FakePerception()`; `FixtureReplay(directory:)`, frames/snapshot; `PerceptionDebugScreen(directory:)`                         |
| Router       | `AnswerRouter(planner:fast:deep:)`; AnswerRouting; `DeviceFastAnswer(scene:)`; SceneQuerying; `AnswerPlan(subject:tools:)`; `FakePlanner()`, `RulePlanner()`, `ApplePlanner()`, `OfflineDeepAnswer()`; `RouterDebugScreen()`                                                                                                                                           |
| Upload       | `UploadState.load(from:)`; lastError/jobID/name/siteID/captureID                                                                                                                                                                                                                                                                                                       |
| Voice        | `SpeechVoice()`, `FakeVoice()`; VoiceInput; `TranscriptAccumulator()`, receive/text; `VoiceDebugScreen()`                                                                                                                                                                                                                                                              |

No module visibility changes were needed. The Linux test imports AppSupport with
`@testable`, but AppSupport itself imports its dependencies normally, so its
successful build also checks public access for the Support code's package uses.
Apple-only symbols above were checked in their source declarations.

## Validation and remaining risk

Requested command, run with Swift 6.2 and four build jobs:

```sh
. ~/hw-tools/swift/env.sh
mkdir -p .tmp-test-r4
TMPDIR="$PWD/.tmp-test-r4" swift test --package-path apps/ios/App \
  --scratch-path ./.swift-scratch-r4/App --jobs 4
```

Result: all 9 tests passed. This tests AppSupport, not the SwiftUI App target.

Risks in descending order:

1. **Medium — Apple-target compiler passes remain unexecuted here.** Only Xcode
   can settle the exact iOS 26.2 imported actor/Sendable annotations and Swift 6
   region diagnostics. Source review found no additional definite violations;
   that is not proof of an App build passing.
2. **Low — documentation declaration gaps.** Current Apple pages select
   MapContent rather than View ForEach overloads, omit the old orientation-based
   ARFrame transform declaration, add newer task parameters, and fail to expose
   some legacy initializer/overload pages. Apple examples support the unchanged
   calls, but exact historical SDK declarations were not all retrievable. The
   existing module builds are corroborating evidence only, not an App compile.
3. **Low, runtime — existing compatibility assumptions.** Main-thread delegate
   delivery and the immutable ARFrame transfer justify existing preconcurrency /
   unchecked boundaries. They require a device run for runtime validation;
   this compile-only review made no lifecycle or recording behavior changes.

## Phone training Build A (2026-11-26)

Source review only on Linux, without an Apple SDK or network. The five new
Apple-only files are listed below. Public msplat signatures were checked against
the local v3.0.0 Swift sources; the complete symbol/line inventory and acceptance
limits are in [PhoneTrain](../Modules/PhoneTrain/README.md).

- `Modules/PhoneTrain/Sources/PhoneTrain/CaptureDataset.swift`: actor-owned
  `AVURLAsset`, awaited `loadTracks(withMediaType:)`, `AVAssetReader(asset:)`,
  `AVAssetReaderTrackOutput`, `canAdd`, `add`, synchronous sample pull and reader
  status/error/cancel. Track discovery uses the async API; reader pulls are in a
  synchronous actor helper. CoreMedia timestamp conversion, CoreVideo dimensions,
  `CIContext.createCGImage`, CoreGraphics raster drawing and ImageIO JPEG encoding
  stay off MainActor. No synchronous AVAssetImageGenerator API or direct Metal
  factory call is introduced. RGB orientation and iOS 26 reader annotations still
  need an Apple build and a decoded phone fixture.
- `Modules/PhoneTrain/Sources/PhoneTrain/PhoneTrainer.swift`: all session calls
  await `MsplatRuntimeActor`; the session stays private. `ProcessInfo.thermalState`,
  thermal notifications, `os_proc_available_memory`, actor-owned observer token,
  `AsyncStream.makeStream`, termination callback, cooperative sleeps and atomic
  checkpoint rename reviewed. No unchecked Sendable transfer of a session or
  framework object. Step-boundary control is Linux tested; native lifecycle and
  checkpoint semantics remain device checks.
- `Modules/PhoneTrain/Sources/PhoneTrain/ProcessMemory.swift`: `task_info` with
  `TASK_VM_INFO`, `mach_task_self_`, integer-rebound `task_vm_info_data_t` storage
  and count in integer words. Failed queries return nil. Exact Darwin imports and
  the runtime footprint measurement require Xcode/device verification.
- `Modules/PhoneTrain/Sources/PhoneTrain/BenchmarkRunner.swift`: one current trainer,
  forwarded activity/cancel, thermal notification and 250 ms memory timeline,
  `uname`, actor-isolated JSON writes. Task captures only actor references and
  Sendable values; native in-flight operations finish before critical stops.
- `App/TrainBenchmarkScreen.swift`: MainActor SwiftUI `State`, `Environment` scene
  phase, `Task`, detached Sendable capture inventory, `ForEach` enumerated rows,
  `Label`, `ShareLink(item: URL)`, `onChange` and `onDisappear`. No GPU or decoding
  work runs on MainActor. `App/DebugMenu.swift` adds a destination/label
  `NavigationLink` gated by `hex.testflight.debugEnabled` inside the existing
  Testing menu. `project.yml` enables Documents file sharing and open-in-place.

`PhoneTrainPrep`, training policy, boundary policy and report models use only
Foundation/Swift. The package's remote dependency is conditional on a macOS host;
Linux package tests remain entirely local. Apple-only code is guarded by
`canImport(Msplat)` and relevant Apple frameworks. There is no claim that Linux
success type-checks SwiftUI, AVFoundation, Darwin or the binary framework.

## Build B compile self-audit

The complete new/changed Apple-only file list, actor/Metal ownership checks and
pinned SDK symbol locations are in [BUILD_B_REPORT.md](../BUILD_B_REPORT.md).
All changed Apple Swift files received an iOS-target syntax parse and a source
self-audit against the brief. Linux does not type-check Apple SDK code or compile
Metal; no Mac build or device rendering result is claimed.

## Shared appearance (2026-12-30)

Reviewed the iOS 26 target under Swift 6 complete checking. The following are
the additional calls or changed uses beyond the common View inventory above.

- `HexStyle.swift`, `ScanStyle.swift` and consumers in Home, Camera, Settings,
  Account, Pair, consent, training, build and viewer controls use
  [Font.custom(_:size:relativeTo:)](<https://developer.apple.com/documentation/swiftui/font/custom(_:size:relativeto:)>) (iOS 14),
  [Font.monospacedDigit()](<https://developer.apple.com/documentation/swiftui/font/monospaceddigit()>) (13)
  and [View.tracking(_:)](<https://developer.apple.com/documentation/swiftui/view/tracking(_:)>) (16).
  The old relative body call in ScanStyle now selects a text style per size.
  Both static faces come from the prototype Latin variable font at weights
  500 and 600. Checked their PostScript names and tabular figure feature.
  XcodeGen includes App/Fonts through App. The two
  [UIAppFonts](https://developer.apple.com/documentation/bundleresources/information-property-list/uiappfonts)
  filenames (3.2) match, and the OFL travels with them. Check actual font
  registration, fallback for other scripts and accessibility sizes on iPhone.
- [Color.init(_:red:green:blue:opacity:)](<https://developer.apple.com/documentation/swiftui/color/init(_:red:green:blue:opacity:)>)
  (13) takes Double components in sRGB. Immutable Color and CGFloat tokens
  have no UI owner. Capsule, strokeBorder, [background in a shape](<https://developer.apple.com/documentation/swiftui/view/background(_:in:fillstyle:)>)
  and [tint](<https://developer.apple.com/documentation/swiftui/view/tint(_:)>) reuse existing overloads (15 for material and tint).
  The camera timer and stop mark own the recording colour.
- `ScanMeshRenderer`, `SavedSplatRenderer` and `TrainingMetalView` share a
  computed [MTLClearColor](https://developer.apple.com/documentation/metal/mtlclearcolor)
  (iOS 8) using the same four Double arguments as before. The mesh pass with
  a camera still uses dontCare. No capture or shader logic changes.
  Linux cannot check the Apple declarations, SwiftUI layout or GPU output.

## Places and the full-screen viewer (2026-12-30)

Source review against Apple's declarations for the iOS 26 app. Minimum iOS
versions below apply to the new or moved uses. The existing file index above
covers the common View, Foundation, AVKit and Metal calls.

- HomeScreen, PlacesGallery and PlaceScreen use one
  [Namespace](https://developer.apple.com/documentation/swiftui/namespace)
  and [matchedGeometryEffect](<https://developer.apple.com/documentation/swiftui/view/matchedgeometryeffect(id:in:properties:anchor:issource:)>) (14).
  ScanPlace.ID is Hashable and only one branch is mounted at rest.
  [withAnimation](<https://developer.apple.com/documentation/swiftui/withanimation(_:_:)>) and the
  [timing curve](<https://developer.apple.com/documentation/swiftui/animation/timingcurve(_:_:_:_:duration:)>) (13)
  use the prototype's smoothstep over 360 ms. The
  [opacity transition](<https://developer.apple.com/documentation/swiftui/anytransition/animation(_:)>) (13)
  uses the 320 ms fade on the controls. The
  [Reduce Motion](https://developer.apple.com/documentation/swiftui/environmentvalues/accessibilityreducemotion)
  environment value (13) and simulator fixtures suppress this animation as
  in ScanStyle. Check the handoff to the first rendered frame on a phone.
- The [lazy grid](https://developer.apple.com/documentation/swiftui/lazyvgrid)
  (14) retains the original GridItem and ForEach pattern. The
  [scroll proxy](<https://developer.apple.com/documentation/swiftui/scrollviewproxy/scrollto(_:anchor:)>) (14)
  receives the place ID from onAppear inside ScrollViewReader.
  [Scroll indicators](<https://developer.apple.com/documentation/swiftui/view/scrollindicators(_:axes:)>) (16)
  and [refreshable](<https://developer.apple.com/documentation/swiftui/view/refreshable(action:)>) (15)
  match the previous gallery. PlaceRefresh is a MainActor
  [ViewModifier](https://developer.apple.com/documentation/swiftui/viewmodifier) (13)
  with a [keyed task](<https://developer.apple.com/documentation/swiftui/view/task(id:name:priority:file:line:_:)>) (15).
  Only a file URL crosses into the detached size check. The original
  inventory and history reads still use Sendable values.
- PlaceScanButton and the gallery use [Image by name](<https://developer.apple.com/documentation/swiftui/image/init(_:bundle:)>) and
  [shadow](<https://developer.apple.com/documentation/swiftui/view/shadow(color:radius:x:y:)>) (13),
  [overlay](<https://developer.apple.com/documentation/swiftui/view/overlay(alignment:content:)>) (15)
  and [LinearGradient](<https://developer.apple.com/documentation/swiftui/lineargradient/init(colors:startpoint:endpoint:)>) (13).
  XcodeGen's App source includes Assets.xcassets, both new views and both
  Support files. PlaceMark, PlaceScan and EmptyRoom are universal SVG image
  sets. Check actool output, the gradient, safe areas and largest type sizes on Mac.
- PlaceRoute drives a [sheet](<https://developer.apple.com/documentation/swiftui/view/sheet(ispresented:ondismiss:content:)>) (13)
  containing the same [NavigationStack](https://developer.apple.com/documentation/swiftui/navigationstack)
  and [detents](<https://developer.apple.com/documentation/swiftui/view/presentationdetents(_:)>) as DebugMenu (16).
  [Corner radius](<https://developer.apple.com/documentation/swiftui/view/presentationcornerradius(_:)>)
  and [presentation background](<https://developer.apple.com/documentation/swiftui/view/presentationbackground(_:)>) (16.4)
  accept CGFloat and a Color shape style. The actions use
  [topBarLeading](https://developer.apple.com/documentation/swiftui/toolbaritemplacement/topbarleading) (14)
  opposite the existing trailing item. ScanOperation supplies
  [Binding get/set](<https://developer.apple.com/documentation/swiftui/binding/init(get:set:)>) (13)
  for the existing confirmation sheets, [popover](<https://developer.apple.com/documentation/swiftui/view/popover(ispresented:attachmentanchor:arrowedge:content:)>) (13)
  and [full screen covers](<https://developer.apple.com/documentation/swiftui/view/fullscreencover(ispresented:ondismiss:content:)>) (14).
  [ShareLink](https://developer.apple.com/documentation/swiftui/sharelink) (16)
  still takes one URL. Verify detent changes, dismissal and nested covers in the UI run.
- PlaceViewer uses [Observable](<https://developer.apple.com/documentation/observation/observable()>) (17)
  on MainActor like PhoneAccount. ScanViewer's two-argument
  [onChange with initial delivery](<https://developer.apple.com/documentation/swiftui/view/onchange(of:initial:_:)>) (17)
  observes Equatable layer arrays, an optional URL and a Bool. SceneKit
  objects, Metal coordinators and their gesture callbacks stay in the viewer.
  Both MainActor coordinators take weak references to the controls in
  updateUIView. Only drag, zoom or a successful hit reveals Centre.
  PlacePresentation's calendar math uses
  [startOfDay](<https://developer.apple.com/documentation/foundation/calendar/startofday(for:)>) and
  [dateComponents between dates](<https://developer.apple.com/documentation/foundation/calendar/datecomponents(_:from:to:)-2kcg>) (8).
  Linux compiles and exercises the presentation logic and DEBUG boards.
- Place rows use [selected traits](<https://developer.apple.com/documentation/swiftui/view/accessibilityaddtraits(_:)>) (14),
  [accessibility values](<https://developer.apple.com/documentation/swiftui/view/accessibilityvalue(_:)>) (16)
  and [identifiers](<https://developer.apple.com/documentation/swiftui/view/accessibilityidentifier(_:)>) (14).
  HexUITests uses the existing XCTest UI automation API (iOS 9 family).
  Apple documents [matching](<https://developer.apple.com/documentation/xcuiautomation/xcuielementquery/matching(_:)>),
  [element at index](<https://developer.apple.com/documentation/xcuiautomation/xcuielementquery/element(boundby:)>)
  and [isSelected](https://developer.apple.com/documentation/xcuiautomation/xcuielementattributes/isselected)
  without individual introduction versions. Only Xcode can verify the actual
  accessibility tree, hittability, Metal output and screenshots.

## Place controls and last camera pictures (2026-12-30)

- PlaceScreen and PlaceDock reuse the existing MainActor sheet binding,
  ShareLink (iOS 16), horizontal ScrollView and button labels (13 and 14).
  The single optional panel owns the grip, camera enlargement and sheets.
  A late dismissal only clears a sheet. The 26 pt dock spacing is independent
  of the controls' 44 pt minimum hit areas. The trace uses
  [GeometryReader](https://developer.apple.com/documentation/swiftui/geometryreader)
  and [offset](<https://developer.apple.com/documentation/swiftui/view/offset(x:y:)>) (13).
- PlaceFeed is Sendable and uses the app's PhoneReads request and redirect
  delegate. [ISO8601FormatStyle](https://developer.apple.com/documentation/foundation/date/iso8601formatstyle)
  (15) accepts the timestamp variants exercised in the package tests.
  [URL.appending(queryItems:)](<https://developer.apple.com/documentation/foundation/url/appending(queryitems:)>) (16)
  scopes the preview size to the version owned by this scene.
- CameraStill uses [URLSession.data(for:delegate:)](<https://developer.apple.com/documentation/foundation/urlsession/data(for:delegate:)>) (15)
  like ViewerSource, then the same [Image IO thumbnail](<https://developer.apple.com/documentation/imageio/cgimagesourcecreatethumbnailatindex(_:_:_:)>) and
  [UIImage orientation initializer](<https://developer.apple.com/documentation/uikit/uiimage/init(cgimage:scale:orientation:)-2ouhh>) (4)
  as CapturePreview. Decode happens outside the view body. The main actor
  replaces a still only after successful decoding. Verify rotation, timestamp
  legibility, the single-scan sheet and grip dismissal on the simulator.
  The existing LiveKit publisher has no camera playback surface.

## Activity and dated visits (2026-12-30)

- The project includes App recursively. ActivityData, ActivityHistory,
  ActivityPlayback and ActivityScale are also compiled in AppSupport. The
  clock is main-actor Observation state like PlaceViewer. The Sendable
  values store absolute times. [Calendar.dateInterval](<https://developer.apple.com/documentation/foundation/calendar/dateinterval(of:for:)>) (10)
  and day addition preserve local boundaries. The history request uses
  [ISO8601FormatStyle.format](<https://developer.apple.com/documentation/foundation/date/iso8601formatstyle/format(_:)>) (15)
  with fractions. Activity and alert requests reuse PhoneReads and the
  existing transport. Changes are single writes with no automatic retry.
- [Canvas](https://developer.apple.com/documentation/swiftui/canvas) (15)
  takes immutable plot values. Its [GraphicsContext](https://developer.apple.com/documentation/swiftui/graphicscontext)
  fills rectangular Paths and resolves, measures and draws Text (15).
  [Text.font](<https://developer.apple.com/documentation/swiftui/text/font(_:)>) and
  [foregroundColor](<https://developer.apple.com/documentation/swiftui/text/foregroundcolor(_:)>) (13)
  both return Text, needed by resolve. [Two-digit hours](<https://developer.apple.com/documentation/foundation/date/formatstyle/symbol/hour/twodigits(ampm:)>) and
  monospaced digits (15) use the app's existing Instrument Sans fonts.
- [DragGesture](https://developer.apple.com/documentation/swiftui/draggesture),
  TapGesture and simultaneousGesture (13) share the ruler with
  [MagnifyGesture](https://developer.apple.com/documentation/swiftui/magnifygesture) (17).
  Check the pinch anchor and gesture arbitration on device, including the
  scrolling case. [Adjustable actions](<https://developer.apple.com/documentation/swiftui/view/accessibilityadjustableaction(_:)>) (13)
  step the single ruler element between marks. Row buttons, TextField (13)
  and the existing confirmation dialog pattern (available by 16) stay in
  the one place sheet. Test large text and VoiceOver on the simulator.
- Only the displayed frame accepts input ([allowsHitTesting](<https://developer.apple.com/documentation/swiftui/view/allowshittesting(_:)>) 13,
  [accessibilityHidden](<https://developer.apple.com/documentation/swiftui/view/accessibilityhidden(_:)>) 14).
  A local visit reuses ScanViewer. History previews use
  [URLSession.download](<https://developer.apple.com/documentation/foundation/urlsession/download(for:delegate:)>) (15)
  with the same redirect delegate as ViewerSource. NativeMesh loads the
  temporary file before cleanup. SceneKit construction and state changes
  stay on the main actor. Verify GLTFKit2 with a downloaded file, memory
  pressure during handoff and the first visible Metal frame on the Mac.
- The UI runner targets iOS 26. Apple lists the XCUITest
  [coordinate drag](<https://developer.apple.com/documentation/xcuiautomation/xcuicoordinate/press(forduration:thendragto:)>) and
  [double tap](<https://developer.apple.com/documentation/xcuiautomation/xcuielement/doubletap()>) for iOS
  without an introduction number. The synthetic Workshop waits for the
  selected frame and the existing viewer.canvas draw signal.

## Recording and the saved place (2026-12-30)

- FeaturePointPreview is a passive SwiftUI [Canvas](https://developer.apple.com/documentation/swiftui/canvas)
  (15, as in BuildingScreen) using [Path ellipses](<https://developer.apple.com/documentation/swiftui/path/init(ellipsein:)>) (13).
  A [UIViewRepresentable](https://developer.apple.com/documentation/swiftui/uiviewrepresentable)
  (13, like ARCameraView) supplies the [window](https://developer.apple.com/documentation/uikit/uiview/window).
  The main actor searches its [subviews](https://developer.apple.com/documentation/uikit/uiview/subviews)
  for the existing [ARView.session](https://developer.apple.com/documentation/realitykit/arview/session)
  (13) with this exact [delegate](https://developer.apple.com/documentation/arkit/arsession/delegate)
  (11). UIKit lists the view properties without a separate iOS introduction,
  available with UIView (2). Both references are weak. Verify discovery,
  rotation and the view hierarchy on a LiDAR phone. A missing surface yields
  no inset. This uses no second session, frame delegate or camera configuration.
- Like CameraModel and MeshScan, the inset reads
  [currentFrame](https://developer.apple.com/documentation/arkit/arsession/currentframe)
  and [trackingState](https://developer.apple.com/documentation/arkit/arcamera/trackingstate-6i3pt)
  (11). [rawFeaturePoints](https://developer.apple.com/documentation/arkit/arframe/rawfeaturepoints)
  is optional and [points](https://developer.apple.com/documentation/arkit/arpointcloud/points-4vkif)
  returns an array of SIMD3 floats (11). No frame crosses an await.
  The projection samples at most 500 points twice a second, retains at most
  1,500 occupied cells and skips updates while hot. Coverage uses the
  camera model's surface credit, independently of these points.
- The existing PhoneModel [thermal state](https://developer.apple.com/documentation/foundation/processinfo/thermalstate-swift.property)
  (11), capture exposure shortfall and motion warning feed the readout.
  [Available capacity for important usage](https://developer.apple.com/documentation/foundation/urlresourcevalues/volumeavailablecapacityforimportantusage)
  (11, as in AppleReconstruction) is checked in a utility task using only
  the directory URL. The 512 MiB warning has no effect on the writer.
  Verify warnings, a call, background and Stop on device.
- SavedPlace uses the place's ScanViewer and PlaceViewer. More presents
  the detailed status and [navigationDestination](<https://developer.apple.com/documentation/swiftui/view/navigationdestination(ispresented:destination:)>)
  (16, as in the app host) for Improve. The status line uses GeometryReader
  (13) and an aligned overlay (15). [onChange with initial](<https://developer.apple.com/documentation/swiftui/view/onchange(of:initial:_:)>) (17)
  handles an already seeded fixture. All files are under the App source
  glob. Only ScanPresentation joins AppSupport. No new project resources.

## After Stop (30 December 2026)

Source and Apple documentation review for iOS 26, Swift 6. No Apple SDK
build here. SavedPlace and the alternate upload view now use AfterStopPreview.
The existing App source glob includes both new views and both Support files.
No plist, entitlement, framework dependency or package change.

- AfterStopPreview uses the same SwiftUI [keyed tasks](<https://developer.apple.com/documentation/swiftui/view/task(id:name:priority:file:line:_:)>) (15),
  [opacity transition](https://developer.apple.com/documentation/swiftui/anytransition/opacity)
  and [UIViewRepresentable](https://developer.apple.com/documentation/swiftui/uiviewrepresentable)
  (13) as the place viewer. The unused pre-record slot accepts an
  [AnyView](https://developer.apple.com/documentation/swiftui/anyview) (13).
  The [tap gesture](<https://developer.apple.com/documentation/swiftui/view/ontapgesture(count:perform:)>) (13)
  advancing simulated measurements exists only on the Debug build board.
- Like ScanViewer, ScanTurntable keeps the [MTKView](https://developer.apple.com/documentation/metalkit/mtkview)
  and [delegate](https://developer.apple.com/documentation/metalkit/mtkviewdelegate) (9)
  on the main actor with a preconcurrency MetalKit import. The requested
  [frame rate](https://developer.apple.com/documentation/metalkit/mtkview/preferredframespersecond)
  is 30. [isPaused](https://developer.apple.com/documentation/metalkit/mtkview/ispaused)
  and [enableSetNeedsDisplay](https://developer.apple.com/documentation/metalkit/mtkview/enablesetneedsdisplay)
  (9) switch to explicit redraw. The [drawable](https://developer.apple.com/documentation/metalkit/mtkview/currentdrawable)
  (9) and command buffer are optional. As in OrbitView, [completion](<https://developer.apple.com/documentation/metal/mtlcommandbuffer/addcompletedhandler(_:)>)
  (8) returns to the main actor for the accessibility identifier.
- [Touches](<https://developer.apple.com/documentation/uikit/uiresponder/touchesbegan(_:with:)>) (2),
  [pan](https://developer.apple.com/documentation/uikit/uipangesturerecognizer)
  and [pinch](https://developer.apple.com/documentation/uikit/uipinchgesturerecognizer)
  (3.2) take over the existing SplatOrbit. UIKit's window, layout and redraw
  hooks are on UIView (2), [contentScaleFactor](https://developer.apple.com/documentation/uikit/uiview/contentscalefactor)
  is 4 and [UIColor from Color](<https://developer.apple.com/documentation/uikit/uicolor/init(_:)>) is 14.
  [Media time](<https://developer.apple.com/documentation/quartzcore/cacurrentmediatime()>),
  the [layer mask](https://developer.apple.com/documentation/quartzcore/calayer/mask)
  and [disabled implicit actions](<https://developer.apple.com/documentation/quartzcore/catransaction/setdisableactions(_:)>) (2),
  [shape](https://developer.apple.com/documentation/quartzcore/cashapelayer)
  and [gradient locations](https://developer.apple.com/documentation/quartzcore/cagradientlayer/locations) (3),
  and [path segments](<https://developer.apple.com/documentation/coregraphics/cgmutablepath/addline(to:transform:)>) (7)
  keep the path and fill on the mesh clock.
- The app already reads [Low Power Mode](https://developer.apple.com/documentation/foundation/processinfo/islowpowermodeenabled)
  (9) and PhoneModel.tooHot. The [power](https://developer.apple.com/documentation/foundation/nsnotification/name-swift.struct/nsprocessinfopowerstatedidchange)
  (9) and [thermal](https://developer.apple.com/documentation/foundation/processinfo/thermalstatedidchangenotification)
  (11) notifications arrive through [Combine](<https://developer.apple.com/documentation/foundation/notificationcenter/publisher(for:object:)>) (13)
  on the main queue. Also check app inactivity, covering sheets, manual control
  and Reduce Motion on hardware.
- The Sendable preview source builds the same LiveSplat renderer and buffers
  as ViewerScene in a background task. [Mapped data](https://developer.apple.com/documentation/foundation/nsdata/readingoptions/alwaysmapped)
  (5), [modification date](https://developer.apple.com/documentation/foundation/urlresourcevalues/contentmodificationdate)
  (8) and [Caches](https://developer.apple.com/documentation/foundation/url/cachesdirectory) (16)
  keep the PLY copy separate. Like CapturePreview, the sampler uses
  [Image I/O](<https://developer.apple.com/documentation/imageio/cgimagesourcecreatethumbnailatindex(_:_:_:)>) (4)
  or [AVAssetImageGenerator](<https://developer.apple.com/documentation/avfoundation/avassetimagegenerator/image(at:)>) (16)
  with [CMTime](<https://developer.apple.com/documentation/coremedia/cmtime/init(seconds:preferredtimescale:)>) (4).
  The generator stays local. Check CGImage sendability against the SDK.
- HistoricalMesh and AfterStopPreview share the [download](<https://developer.apple.com/documentation/foundation/urlsession/download(for:delegate:)>) (15)
  and GLTFKit2 conversion. The existing NativeMesh wrapper crosses the async
  boundary. SceneKit conversion, [SCNView](https://developer.apple.com/documentation/scenekit/scnview)
  (8, deprecated in 26) and orbit handoff stay on the main actor. Check both
  published versions, their framing and memory use on a device.

## Scan warnings and place recovery (30 December 2026)

- FeaturePointPreview reads the current frame through CaptureCamera.exposure.
  [ARCamera.exposureDuration](https://developer.apple.com/documentation/arkit/arcamera/exposureduration)
  (13), [device ISO](https://developer.apple.com/documentation/avfoundation/avcapturedevice/iso)
  (8) and the configured [frames per second](https://developer.apple.com/documentation/arkit/arconfiguration/videoformat-swift.class/framespersecond)
  (11.3) already feed the recorder. The inset takes a value copy before any
  suspension. The threshold is the noise ceiling and a full frame interval.
  No exposure lock, format, device property or session delegate is changed.
- HistoryIssue distinguishes [URL errors](https://developer.apple.com/documentation/foundation/urlerror/code)
  (8) from the Networking module's HTTP status and invalid response.
  HistorySignIn opens the existing expanded account via
  [NavigationLink](https://developer.apple.com/documentation/swiftui/navigationlink)
  and reloads on [disappearance](<https://developer.apple.com/documentation/swiftui/view/ondisappear(perform:)>)
  (13). The place owns the sheet across scan changes. The per-scan viewer
  and PlaceRefresh's keyed task (15) follow the selected capture.
- ScanTurntableSource holds immutable Sendable fields. LiveSplat declares
  ScanMeshRenderer and ScanMeshBuffers as unchecked Sendable and RoomCutaway
  as Sendable, as required by the existing ViewerScene. The source is built
  once in a background task. Only the main-actor surface calls render. The
  compiler relies on those existing unchecked conformances for Metal state.

## Expert sheet and measurement (iOS 26, Swift 6)

- PlaceScreen uses [AppStorage](https://developer.apple.com/documentation/swiftui/appstorage)
  (14) with a Bool default of false and a separate fixture key. The
  [Toggle](https://developer.apple.com/documentation/swiftui/toggle),
  [labelsHidden](<https://developer.apple.com/documentation/swiftui/view/labelshidden()>)
  and [GeometryReader](https://developer.apple.com/documentation/swiftui/geometryreader)
  start at 13. ExpertSheet uses one horizontal ScrollView (13), a
  [LazyVStack](https://developer.apple.com/documentation/swiftui/lazyvstack)
  (14) and the same [initial onChange](<https://developer.apple.com/documentation/swiftui/view/onchange(of:initial:_:)>)
  (17) as PlaceScreen. Section selection and PlaceViewer are main-actor state.
- File inspection uses Foundation URLResourceValues
  [isRegularFile](https://developer.apple.com/documentation/foundation/urlresourcevalues/isregularfile),
  [isSymbolicLink](https://developer.apple.com/documentation/foundation/urlresourcevalues/issymboliclink)
  and [fileSize](https://developer.apple.com/documentation/foundation/urlresourcevalues/filesize)
  (optional values, 8). The utility task takes a Sendable CaptureRow and
  file key and returns values. The view checks cancellation before publishing.
  [ShareLink](https://developer.apple.com/documentation/swiftui/sharelink)
  (16) takes a file URL like the existing model share. Date
  [standard time](https://developer.apple.com/documentation/foundation/date/formatstyle/timestyle/standard)
  (15) includes seconds.
- ScanViewer uses the existing orbit pose, [SCNNode.simdTransform](https://developer.apple.com/documentation/scenekit/scnnode/simdtransform)
  (8) and Metal projection. A [tap recognizer](https://developer.apple.com/documentation/uikit/uitapgesturerecognizer)
  [waits for double tap to fail](<https://developer.apple.com/documentation/uikit/uigesturerecognizer/require(tofail:)>)
  (3.2). Only scene and ray values cross into the existing detached hit test.
  The main-actor coordinator checks the revision, tool, points and wall cut,
  then updates [CAShapeLayer](https://developer.apple.com/documentation/quartzcore/cashapelayer)
  (3) paths with [CATransaction](https://developer.apple.com/documentation/quartzcore/catransaction)
  (2) implicit actions disabled. CGMutablePath
  [addEllipse](<https://developer.apple.com/documentation/coregraphics/cgmutablepath/addellipse(in:transform:)>)
  (7) marks hits and [closeSubpath](<https://developer.apple.com/documentation/coregraphics/cgmutablepath/closesubpath()>)
  (2) joins the area. UIColor from SwiftUI Color (14) uses the app palette.
- The App source glob includes ExpertSheet and Support/ExpertTools. Package tests
  use the latter directly. The UI flow reuses XCUIElement normalized coordinates
  from the time ruler. Check projected dots against mesh touches, horizontal
  tab scrolling, switch accessibility and ShareLink presentation on the Mac.

## Preview cleanup and smoke tests (iOS 26, Swift 6)

- HexApp starts a detached background task with URL values. Cleanup uses
  [cachesDirectory](https://developer.apple.com/documentation/foundation/url/cachesdirectory)
  (16), [contentsOfDirectory](<https://developer.apple.com/documentation/foundation/filemanager/contentsofdirectory(atpath:)>)
  (2), URL resource flags (8) and [removeItem](<https://developer.apple.com/documentation/foundation/filemanager/removeitem(at:)>)
  (4). HomeScreen calls cleanup only after successful deletion. The startup
  sweep retains freed scans and skips unreadable inventories.
- Fixture resets use [removeObject](<https://developer.apple.com/documentation/foundation/userdefaults/removeobject(forkey:)>)
  (2) for the testing key. PlaceScreen uses the existing HStack (13) for
  independent actions. The Expert test uses the existing XCUIElement swipe
  on the Events button. No new target, resource or entitlement is required.

## Saved scan and visible controls (iOS 26, Swift 6)

- CameraScreen shares its existing CapturePreview read with both saved views
  and checks the directory before sharing the image. The user-initiated
  detached reduction receives only a URL. ScanTurntable schedules one
  [draw](<https://developer.apple.com/documentation/metalkit/mtkview/draw()>) (9)
  for a paused view after layout. The command handler reads
  [status](https://developer.apple.com/documentation/metal/mtlcommandbuffer/status)
  and [completed](https://developer.apple.com/documentation/metal/mtlcommandbufferstatus/completed)
  (8) before sending the result to the main actor. The first frame removes
  the poster. The record ring uses [ProgressView](https://developer.apple.com/documentation/swiftui/progressview)
  (14) with [large](https://developer.apple.com/documentation/swiftui/controlsize/large)
  [control size](<https://developer.apple.com/documentation/swiftui/view/controlsize(_:)>) (15).
- ExpertSheet reads [visibleRect](https://developer.apple.com/documentation/swiftui/scrollgeometry/visiblerect)
  and [contentSize](https://developer.apple.com/documentation/swiftui/scrollgeometry/contentsize)
  in [onScrollGeometryChange](<https://developer.apple.com/documentation/swiftui/view/onscrollgeometrychange(for:of:action:)>)
  (18). Only an [Edge.Set](https://developer.apple.com/documentation/swiftui/edge/set)
  (13) crosses to the action. The button uses [ScrollViewReader](https://developer.apple.com/documentation/swiftui/scrollviewreader)
  and [scrollTo](<https://developer.apple.com/documentation/swiftui/scrollviewproxy/scrollto(_:anchor:)>)
  (14). PlacesGallery uses [onScrollVisibilityChange](<https://developer.apple.com/documentation/swiftui/view/onscrollvisibilitychange(threshold:_:)>)
  (18). CameraPicture checks the local day with
  [Calendar.isDate](<https://developer.apple.com/documentation/foundation/calendar/isdate(_:insamedayas:)>) (8).
- HexUITests now compares [element frames](https://developer.apple.com/documentation/xcuiautomation/xcuielementattributes/frame)
  with the [intersection](<https://developer.apple.com/documentation/corefoundation/cgrect/intersection(_:)>) (7)
  of the strip and window before testing hittability. The test swipes the
  strip itself. XCUIAutomation runs only in the Xcode test target.
  Linux cannot check the simulator's first drawable or accessibility frames.

## Bounded preview work and load timings (iOS 26, Swift 6)

- The existing detached jobs send a ScanPath value and an optional main-actor
  trace. Only UI tests create the trace. The calling executor records each
  timestamp before the main actor publishes the text. The app never logs
  file names or capture identifiers. The still path uses [Canvas](https://developer.apple.com/documentation/swiftui/canvas)
  (15), [addLines](<https://developer.apple.com/documentation/swiftui/path/addlines(_:)>) (13)
  and [CGRect.union](<https://developer.apple.com/documentation/corefoundation/cgrect/union(_:)>) (7).
  ScanTurntable retains its paused Metal view while waiting for a new layout
  or visibility interval. The gallery's three slots use existing SwiftUI state
  and visibility callbacks.
- HexUITests polls the frame with [RunLoop.run](<https://developer.apple.com/documentation/foundation/runloop/run(until:)>) (2)
  before evaluating the existing readiness predicate. The Expert strip uses
  [insetBy](<https://developer.apple.com/documentation/corefoundation/cgrect/insetby(dx:dy:)>) (7)
  for the one-point edge allowance. [XCTAttachment](<https://developer.apple.com/documentation/xctest/xctattachment/init(string:)>)
  stores timings in the Xcode test result, including on a canvas timeout.

## Place layout, camera cover and Settings (iOS 26, Swift 6)

- PlaceScreen gives the header, viewport, Centre control and dock separate
  space in a VStack. It uses [layoutPriority](<https://developer.apple.com/documentation/swiftui/view/layoutpriority(_:)>)
  and [fixedSize](<https://developer.apple.com/documentation/swiftui/view/fixedsize(horizontal:vertical:)>) (13).
  PlacesGallery reserves the Scan button with a vertical
  [safeAreaInset](<https://developer.apple.com/documentation/swiftui/view/safeareainset(edge:alignment:spacing:content:)-4s51l>)
  (15). PlaceFit updates only the current Metal coordinator's orbit when the
  viewport aspect changes.
- The opening illustration reuses the main-actor CameraWindow lookup.
  [ARSession.currentFrame](https://developer.apple.com/documentation/arkit/arsession/currentframe)
  (11) is checked for presence on the attached session. The view retains no
  frame, creates no session and leaves the existing readiness checks in place.
- Expert uses [calendar comparison](<https://developer.apple.com/documentation/foundation/calendar/isdate(_:equalto:togranularity:)>) (8),
  [year](<https://developer.apple.com/documentation/foundation/date/formatstyle/year(_:)>) and
  [local time](<https://developer.apple.com/documentation/foundation/date/formatted(date:time:)>) (15).
  Settings opens the existing PairSheet. CameraHost retains [onOpenURL](<https://developer.apple.com/documentation/swiftui/view/onopenurl(perform:)>)
  and [onContinueUserActivity](<https://developer.apple.com/documentation/swiftui/view/oncontinueuseractivity(_:perform:)>) (14)
  on the navigation stack.

## Camera header and scroll corrections (iOS 26, Swift 6)

- Both camera headers use [Layout](https://developer.apple.com/documentation/swiftui/layout)
  (iOS 16). The two edge groups report their [sizes](<https://developer.apple.com/documentation/swiftui/layoutsubview/sizethatfits(_:)>)
  under a [width proposal](<https://developer.apple.com/documentation/swiftui/proposedviewsize/init(width:height:)>).
  The [centre anchor](<https://developer.apple.com/documentation/swiftui/layoutsubview/place(at:anchor:proposal:)>)
  keeps the name on the screen axis even when only one edge has controls.
- HexUITests uses the existing normalized coordinates with a [slow drag and hold](<https://developer.apple.com/documentation/xcuiautomation/xcuicoordinate/press(forduration:thendragto:withvelocity:thenholdforduration:)>)
  after passing a target. This is an XCTest runner API with no app deployment requirement.
  Trace polling uses the same bounded RunLoop approach as the readiness check.

## Gallery stills and camera overlays (iOS 26, Swift 6)

- GalleryPreviews is a serial actor. Its synchronous draw closure runs off the
  main actor with no suspension between cache lookup and publication. Only
  encoded Data crosses back to PlacesGallery. GalleryRenderer follows the
  saved cutaway Metal test with a BGRA8 [texture](<https://developer.apple.com/documentation/metal/mtltexturedescriptor/texture2ddescriptor(pixelformat:width:height:mipmapped:)>) (8)
  in [shared storage](https://developer.apple.com/documentation/metal/mtlstoragemode/shared) (9).
  It [waits for completion](<https://developer.apple.com/documentation/metal/mtlcommandbuffer/waituntilcompleted()>) (8)
  on that actor before [reading the pixels](<https://developer.apple.com/documentation/metal/mtltexture/getbytes(_:bytesperrow:from:mipmaplevel:)>) (8).
  The interactive viewer keeps its existing asynchronous display path.
- The [bitmap context](<https://developer.apple.com/documentation/coregraphics/cgcontext/init(data:width:height:bitspercomponent:bytesperrow:space:bitmapinfo:)-4fkaf>) (2)
  owns the [pixel memory](https://developer.apple.com/documentation/coregraphics/cgcontext/data) (2).
  Little-endian premultiplied-first matches Metal BGRA in [sRGB](https://developer.apple.com/documentation/coregraphics/cgcolorspace/srgb) (9).
  [makeImage](<https://developer.apple.com/documentation/coregraphics/cgcontext/makeimage()>) (2)
  and [pngData](<https://developer.apple.com/documentation/uikit/uiimage/pngdata()>) (12)
  use the same image APIs as ReplayRGB and PhoneTrainingFactory. SwiftUI displays
  the [decoded image](<https://developer.apple.com/documentation/uikit/uiimage/init(data:)>) (2).
- The path, frames and marker share a bounds check before Core Animation
  placement. The pre-recording badge is a second VStack child (13). Neither
  change adds a timer or touches the camera session.

## Place and Settings review (2026-12-30)

- HexStyle uses [ToggleStyle](https://developer.apple.com/documentation/swiftui/togglestyle)
  and the configuration's [isOn](https://developer.apple.com/documentation/swiftui/togglestyleconfiguration/ison)
  (iOS 13). The visible button handles touch and VoiceOver. It uses
  [accessibilityAddTraits](<https://developer.apple.com/documentation/swiftui/view/accessibilityaddtraits(_:)>) (14)
  with [isToggle](https://developer.apple.com/documentation/swiftui/accessibilitytraits/istoggle) (17)
  and the same [accessibilityValue](<https://developer.apple.com/documentation/swiftui/view/accessibilityvalue(_:)>) (16)
  as ExpertSheet's wall control. The mark alone has an explicit Expert label.
- IncompletePicture uses AfterStopPreview's still reader and
  [image generator](<https://developer.apple.com/documentation/avfoundation/avassetimagegenerator/image(at:)>) (16).
  It loads [duration](https://developer.apple.com/documentation/avfoundation/avpartialasyncproperty/duration) (15)
  and checks [seconds](https://developer.apple.com/documentation/coremedia/cmtime/seconds) (4)
  before requesting a frame near the end. The generator stays in the reader task.
  Only the CGImage returns to SwiftUI's [decorative image](<https://developer.apple.com/documentation/swiftui/image/init(decorative:scale:orientation:)>) (13).
- The gallery, wall selection and date labels reuse the existing SwiftUI and
  Foundation calls. The globe menu uses a [localized date template](<https://developer.apple.com/documentation/foundation/dateformatter/setlocalizeddateformatfromtemplate(_:)>) (8).
  Linux checks the date and visibility rules. The knob, VoiceOver switch
  behaviour, decoded pictures and Metal output need Apple hardware or a simulator.

## Textured place walls (2026-12-30)

- ScanViewer reads each geometry node's [world transform](https://developer.apple.com/documentation/scenekit/scnnode/simdworldtransform)
  and its [determinant](https://developer.apple.com/documentation/simd/simd_float4x4/determinant)
  once at load. The SceneKit node APIs for [children](https://developer.apple.com/documentation/scenekit/scnnode/childnodes),
  [geometry](https://developer.apple.com/documentation/scenekit/scnnode/geometry)
  and [materials](https://developer.apple.com/documentation/scenekit/scngeometry/materials)
  are available from iOS 8. The app already uses SIMD matrices in the scene camera.
- TexturedView changes [isDoubleSided](https://developer.apple.com/documentation/scenekit/scnmaterial/isdoublesided)
  and [cullMode](https://developer.apple.com/documentation/scenekit/scnmaterial/cullmode)
  with [back](https://developer.apple.com/documentation/scenekit/scncullmode/back)
  (iOS 8, SceneKit deprecated in iOS 26). Scene traversal and material edits stay
  on the main actor. Only changing the scene sets up the orbit and camera.
  After Stop and standalone views omit the override.
- OpenMVS 2.3.0 [marks camera space](https://github.com/cdcseacave/openMVS/blob/v2.3.0/libs/MVS/SceneReconstruct.cpp#L897-L911)
  and [orients the separating triangles](https://github.com/cdcseacave/openMVS/blob/v2.3.0/libs/MVS/SceneReconstruct.cpp#L1135-L1150)
  toward it. Its [OBJ writer](https://github.com/cdcseacave/openMVS/blob/v2.3.0/libs/MVS/Mesh.cpp#L1561-L1589)
  flips texture coordinates and retains vertex order. The LiDAR path in
  `tools/pipeline/lidar_surface.py` lines 274–284 also winds toward free space.
  Blender's [Y-up conversion](https://github.com/blender/blender/blob/v4.2.0/scripts/addons_core/io_scene_gltf2/blender/exp/gltf2_blender_gather_primitives_extract.py#L85-L88)
  maps (x, y, z) to (x, z, −y), preserving handedness. GLTFKit2 0.5.9
  [passes triangle indices through](https://github.com/warrenm/GLTFKit2/blob/0.5.9/GLTFKit2/GLTFKit2/GLTFSceneKit.m#L164-L228)
  and [applies the node matrix](https://github.com/warrenm/GLTFKit2/blob/0.5.9/GLTFKit2/GLTFKit2/GLTFSceneKit.m#L920).
- Phone USDZ output comes from [PhotogrammetrySession.modelFile](<https://developer.apple.com/documentation/realitykit/photogrammetrysession/request/modelfile(url:detail:geometry:)>) (iOS 17).
  Its documented interface gives no guarantee about room-facing winding.
  A phone result remains double-sided even when it replaces a failed cloud download.

## Place viewer detail (iOS 26, Swift 6)

- [URLSessionTask.delegate](https://developer.apple.com/documentation/foundation/urlsessiontask/delegate)
  selects the task delegate. The header decision is documented on
  [URLSessionDataDelegate](<https://developer.apple.com/documentation/foundation/urlsessiondatadelegate/urlsession(_:datatask:didreceive:completionhandler:)>).
  Use [URLSession](https://developer.apple.com/documentation/foundation/urlsession).dataTask(with:)
  without a completion handler. One ephemeral URLSession has a serial delegate queue,
  no URL cache, credential store or cookies. Its delegate can also forward redirects,
  response disposition, data and completion to the receiver on each task. Check routing,
  connection reuse, cancellation and rejection of a 200 before its body on Darwin.
- [SCNView](https://developer.apple.com/documentation/scenekit/scnview) supplies pointOfView,
  bounds and contentScaleFactor. The view calls super.layoutSubviews() then reports
  size changes while detail is active. Use SCNNode.simdWorldTransform and SCNCamera.fieldOfView
  with projectionDirection for the orbit's symmetric perspective. Check first layout,
  rotation, projection and hitTest with SCNHitTestOption.ignoreHiddenNodes on a phone.
- SCNGeometry.sources(for:), elements, SCNGeometrySource.data and SCNGeometryElement
  data, primitiveType, primitiveCount and bytesPerIndex allow checking triangles and
  rebuilding SCNGeometry with owned indices. Check SCNMaterial.diffuse.contents against
  [MTLTexture](https://developer.apple.com/documentation/metal/mtltexture) width, height,
  pixelFormat and [allocatedSize](https://developer.apple.com/documentation/metal/mtlresource/allocatedsize).
  Verify real ETC2, EAC and ASTC allocations, mipmaps and cutaway on device.
- Decode, check and build detached nodes off MainActor. On MainActor, set cullMode
  and isDoubleSided and call the drawing SCNView's prepare(_:completionHandler:)
  for both cutaway states. Wait for each completion even on cancellation. SCNTransaction.begin,
  disableActions, completionBlock and commit group isHidden, addChildNode and
  removeFromParentNode changes. Check transaction completion without animation,
  renderer retention, hit testing, shader reuse and GPU release on device.
  DispatchGroup.enter, leave and notify delay replacement until the old nodes retire.
- os_proc_available_memory at open and UIApplication.didReceiveMemoryWarningNotification
  set the budget. NotificationCenter.addObserver on the main queue also handles
  didEnterBackgroundNotification and didBecomeActiveNotification. Check applicationState
  on attachment and removeObserver on dismantle. Exercise interruptions during reads,
  GLTFKit2 loading and view preparation. Verify that switching apps retains the
  standing nodes and a background warning still sheds detail.
- Linux checked the changed viewer paths against local Swift 6 stubs, offline.
  Xcode must verify the Objective-C imports, selectors, SDK isolation and
  Sendable annotations, GLTFAsset.load with Data, and the complete SwiftUI body.
