import unittest
import tcl_oem as o
from test_tcl_optional import PHOTO, PhotoFake

# Synthetic minimal grammar, no private device report or identifiers.
POLICY='''Current Device Policy Manager state:
  Enabled Device Admins (User 0, provisioningState: 0):
    mPasswordOwner=-1
    mPasswordTokenHandle=0
    mAppsSuspended=false
    mUserSetupComplete=true
    mAffiliationIds={}
    mNewUserDisclaimer=null
  Constants:
  Device state cache:
    Device Owner Type: -1
    Has PO:
  PersonalAppsSuspensionHelper
    critical packages: 1 app
      0: com.example.critical
    Packages subject to suspension: 2 apps
      0: com.example.optional
      1: com.google.android.apps.photos
  OverlayPackagesProvider
'''
class PolicyTests(unittest.TestCase):
    def test_informational_list(self):
        o.check_policy(POLICY,PHOTO)
        o.check_policy('\ufeff'+POLICY.replace('\n','\r\n'),PHOTO)
    def test_real_mentions(self):
        for extra in ('  Active admin: '+PHOTO,'    required_apps: '+PHOTO,'      0: '+PHOTO):
            with self.subTest(extra=extra), self.assertRaises(RuntimeError):o.check_policy(POLICY+extra,PHOTO)
    def test_management(self):
        for old,new in [('mAppsSuspended=false','mAppsSuspended=true'),('Device Owner Type: -1','Device Owner Type: 0'),('Has PO:','Has PO: 0'),('    mPasswordOwner=-1','    com.example.admin/.Admin:\n    mPasswordOwner=-1'),('  Constants:','  Enabled Device Admins (User 10, provisioningState: 0):'),('    mUserSetupComplete=true','    mUserSetupComplete=false')]:
            with self.subTest(old=old),self.assertRaises(RuntimeError):o.check_policy(POLICY.replace(old,new),PHOTO)
    def test_bad_list(self):
        for old,new in [('2 apps','3 apps'),('1: '+PHOTO,'2: '+PHOTO),('PersonalAppsSuspensionHelper','UnknownHelper'),('  OverlayPackagesProvider','      2: com.example.other'),('  OverlayPackagesProvider',''),('com.example.optional',PHOTO)]:
            with self.subTest(old=old),self.assertRaises(RuntimeError):o.check_policy(POLICY.replace(old,new),PHOTO)
    def test_other_candidate_unchanged(self):
        p='com.tct.retaildemo'
        with self.assertRaises(RuntimeError):o.check_policy(POLICY.replace(PHOTO,p),p)
    def test_denied(self):
        with self.assertRaises(RuntimeError):o.check_policy(POLICY+'Permission denial',PHOTO)
    def test_full_preview(self):
        class PolicyFake(PhotoFake):
            def run(self,*a):
                if a[1:3]==('dumpsys','device_policy'):return POLICY
                return super().run(*a)
        a=PolicyFake();self.assertEqual(o.preview(a,PHOTO)['original'],0);self.assertFalse(a.writes)
