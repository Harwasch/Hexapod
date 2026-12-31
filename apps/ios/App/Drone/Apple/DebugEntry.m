#if DEBUG
#import <UIKit/UIKit.h>

// Keep the temporary entry entirely inside the drone feature. Remove this observer
// when CameraScreen owns presentation. No production +load or hidden deep link.
@interface HexDroneDebugEntry : NSObject
@end
@implementation HexDroneDebugEntry
+ (void)load {
  [NSNotificationCenter.defaultCenter addObserver:self
      selector:@selector(open:) name:UIApplicationDidBecomeActiveNotification object:nil];
}
+ (void)open:(NSNotification *)note {
  [NSNotificationCenter.defaultCenter removeObserver:self];
  Class presenter = NSClassFromString(@"HexDronePresenter");
  SEL show = NSSelectorFromString(@"presentIfRequested");
  if ([presenter respondsToSelector:show]) {
    [presenter performSelector:show withObject:nil afterDelay:0];
  }
}
@end
#endif
