// Petit programme de Jarvis : demande au Mac où il se trouve, puis le nom de la ville.
// Affiche une ligne JSON : {"latitude": .., "longitude": .., "ville": ".."} ou {"erreur": ".."}.
// Il est placé dans Jarvis.app pour que macOS demande l'autorisation au nom de « Jarvis ».
#import <Foundation/Foundation.h>
#import <CoreLocation/CoreLocation.h>

@interface Localisateur : NSObject <CLLocationManagerDelegate>
@property (strong) CLLocationManager *gestionnaire;
@property BOOL fini;
@end

@implementation Localisateur
- (void)ecrire:(NSDictionary *)d {
    NSData *json = [NSJSONSerialization dataWithJSONObject:d options:0 error:nil];
    printf("%s\n", [[[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding] UTF8String]);
    fflush(stdout);
    self.fini = YES;
}
- (void)demarrer {
    self.gestionnaire = [[CLLocationManager alloc] init];
    self.gestionnaire.delegate = self;
    self.gestionnaire.desiredAccuracy = kCLLocationAccuracyKilometer;
    [self verifier];
}
- (void)verifier {
    CLAuthorizationStatus s = self.gestionnaire.authorizationStatus;
    if (s == kCLAuthorizationStatusNotDetermined) {
        [self.gestionnaire requestWhenInUseAuthorization];
    } else if (s == kCLAuthorizationStatusDenied || s == kCLAuthorizationStatusRestricted) {
        [self ecrire:@{@"erreur": @"localisation refusée"}];
    } else {
        [self.gestionnaire requestLocation];
    }
}
- (void)locationManagerDidChangeAuthorization:(CLLocationManager *)g {
    if (!self.fini && g.authorizationStatus != kCLAuthorizationStatusNotDetermined) [self verifier];
}
- (void)locationManager:(CLLocationManager *)g didUpdateLocations:(NSArray<CLLocation *> *)positions {
    if (self.fini) return;
    CLLocation *p = positions.lastObject;
    double lat = round(p.coordinate.latitude * 100) / 100, lon = round(p.coordinate.longitude * 100) / 100;
    [[[CLGeocoder alloc] init] reverseGeocodeLocation:p completionHandler:^(NSArray *lieux, NSError *e) {
        NSString *ville = [lieux.firstObject locality] ?: @"";
        [self ecrire:@{@"latitude": @(lat), @"longitude": @(lon), @"ville": ville}];
    }];
}
- (void)locationManager:(CLLocationManager *)g didFailWithError:(NSError *)e {
    if (!self.fini && e.code != kCLErrorLocationUnknown) [self ecrire:@{@"erreur": e.localizedDescription}];
}
@end

int main(void) {
    @autoreleasepool {
        Localisateur *l = [[Localisateur alloc] init];
        [l demarrer];
        NSDate *limite = [NSDate dateWithTimeIntervalSinceNow:30];  // le temps de répondre à la demande d'autorisation
        while (!l.fini && [limite timeIntervalSinceNow] > 0)
            [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
        if (!l.fini) [l ecrire:@{@"erreur": @"pas de réponse du service de localisation"}];
    }
    return 0;
}
