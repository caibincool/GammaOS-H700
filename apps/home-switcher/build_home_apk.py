"""Build Share-edition Home.apk (local.gamma.freedeckhome, label "Home").

Behavior:
- On boot / HOME key (CATEGORY_HOME):
  - Reads SharedPreferences("share_home_prefs").getString("target_pkg", null)
    (falling back to legacy boolean "use_freedeck").
  - Launches the selected frontend/emulator (ES-DE, FreeDeck, Aiwu, or any custom app),
    falling back to ES-DE -> FreeDeck -> switcher dialog if unavailable.
- When launched from App Drawer / ES-DE / FreeDeck (CATEGORY_LAUNCHER):
  - Shows a D-pad-friendly dialog ("桌面切换") to switch default Home between:
    1. FreeDeck
    2. ES-DE
    3. 爱吾模拟器 (com.aiwu.market)
    4. 自定义模拟器 / 应用... (lists all launchable apps/emulators)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from h700_paths import OUTPUT_DIR, WORK_DIR, android_build_tool, android_keystore

OUT_APK = OUTPUT_DIR / "apps" / "Home.apk"
WORK = WORK_DIR / "build-share-home-apk"

APKTOOL = android_build_tool("APKTOOL", "apktool")
ZIPALIGN = android_build_tool("ZIPALIGN", "zipalign")
APKSIGNER = android_build_tool("APKSIGNER", "apksigner")
KEYSTORE = android_keystore()

APKTOOL_YML = """version: 3.0.3
apkFileName: Home.apk
usesFramework:
  ids:
  - 1
sdkInfo:
  minSdkVersion: 24
  targetSdkVersion: 33
versionInfo:
  versionCode: 4
  versionName: 4.0
doNotCompress:
- resources.arsc
"""

MANIFEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="local.gamma.freedeckhome"
    android:versionCode="4"
    android:versionName="4.0">
    <uses-permission android:name="android.permission.QUERY_ALL_PACKAGES"/>
    <application
        android:label="Home"
        android:icon="@drawable/home_icon"
        android:theme="@android:style/Theme.Translucent.NoTitleBar">
        <activity
            android:name="local.gamma.freedeckhome.HomeActivity"
            android:excludeFromRecents="true"
            android:exported="true"
            android:launchMode="singleTask"
            android:stateNotNeeded="true"
            android:theme="@android:style/Theme.Translucent.NoTitleBar">
            <intent-filter android:priority="1000">
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.HOME"/>
                <category android:name="android.intent.category.DEFAULT"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
    </application>
</manifest>
"""

HOME_ACTIVITY_SMALI = r""".class public Llocal/gamma/freedeckhome/HomeActivity;
.super Landroid/app/Activity;
.source "HomeActivity.java"


# instance fields
.field private mDialog:Landroid/app/AlertDialog;


# direct methods
.method public constructor <init>()V
    .locals 0

    invoke-direct {p0}, Landroid/app/Activity;-><init>()V

    return-void
.end method

.method private findEsdeIntent()Landroid/content/Intent;
    .locals 1

    const-string v0, "org.es_de.frontend"

    invoke-direct {p0, v0}, Llocal/gamma/freedeckhome/HomeActivity;->findPkgIntent(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object v0

    return-object v0
.end method

.method private findPkgIntent(Ljava/lang/String;)Landroid/content/Intent;
    .locals 1

    if-nez p1, :cond_ok

    const/4 p1, 0x0

    return-object p1

    :cond_ok
    invoke-virtual {p0}, Landroid/app/Activity;->getPackageManager()Landroid/content/pm/PackageManager;

    move-result-object v0

    :try_start_0
    invoke-virtual {v0, p1}, Landroid/content/pm/PackageManager;->getLaunchIntentForPackage(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object p1
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    return-object p1

    :catch_0
    const/4 p1, 0x0

    return-object p1
.end method

.method private findFreeDeckIntent()Landroid/content/Intent;
    .locals 5

    invoke-virtual {p0}, Landroid/app/Activity;->getPackageManager()Landroid/content/pm/PackageManager;

    move-result-object v0

    :try_start_coffee
    const-string v1, "com.freedeck.android"

    invoke-virtual {v0, v1}, Landroid/content/pm/PackageManager;->getLaunchIntentForPackage(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object v1
    :try_end_coffee
    .catch Ljava/lang/Exception; {:try_start_coffee .. :try_end_coffee} :catch_coffee

    if-eqz v1, :cond_try_tea

    return-object v1

    :catch_coffee
    :cond_try_tea
    :try_start_tea
    new-instance v1, Landroid/content/Intent;

    const-string v2, "android.intent.action.MAIN"

    invoke-direct {v1, v2}, Landroid/content/Intent;-><init>(Ljava/lang/String;)V

    new-instance v2, Landroid/content/ComponentName;

    const-string v3, "com.freedeck.android.tea"

    const-string v4, "com.freedeck.android.LauncherMug"

    invoke-direct {v2, v3, v4}, Landroid/content/ComponentName;-><init>(Ljava/lang/String;Ljava/lang/String;)V

    invoke-virtual {v1, v2}, Landroid/content/Intent;->setComponent(Landroid/content/ComponentName;)Landroid/content/Intent;

    const/4 v2, 0x0

    invoke-virtual {v0, v1, v2}, Landroid/content/pm/PackageManager;->resolveActivity(Landroid/content/Intent;I)Landroid/content/pm/ResolveInfo;

    move-result-object v2
    :try_end_tea
    .catch Ljava/lang/Exception; {:try_start_tea .. :try_end_tea} :catch_tea

    if-eqz v2, :cond_try_std

    return-object v1

    :catch_tea
    :cond_try_std
    :try_start_std
    const-string v1, "com.freedeck.freedeck"

    invoke-virtual {v0, v1}, Landroid/content/pm/PackageManager;->getLaunchIntentForPackage(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object v1
    :try_end_std
    .catch Ljava/lang/Exception; {:try_start_std .. :try_end_std} :catch_std

    if-eqz v1, :cond_none

    return-object v1

    :catch_std
    :cond_none
    const/4 v0, 0x0

    return-object v0
.end method

.method private findTargetIntent(Ljava/lang/String;)Landroid/content/Intent;
    .locals 1

    const-string v0, "com.freedeck.android"

    invoke-virtual {v0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    if-eqz v0, :cond_other

    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->findFreeDeckIntent()Landroid/content/Intent;

    move-result-object p1

    return-object p1

    :cond_other
    invoke-direct {p0, p1}, Llocal/gamma/freedeckhome/HomeActivity;->findPkgIntent(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object p1

    return-object p1
.end method

.method private getTargetPkg()Ljava/lang/String;
    .locals 3

    const-string v0, "share_home_prefs"

    const/4 v1, 0x0

    invoke-virtual {p0, v0, v1}, Landroid/app/Activity;->getSharedPreferences(Ljava/lang/String;I)Landroid/content/SharedPreferences;

    move-result-object v0

    const-string v1, "target_pkg"

    const/4 v2, 0x0

    invoke-interface {v0, v1, v2}, Landroid/content/SharedPreferences;->getString(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    if-eqz v1, :cond_legacy

    return-object v1

    :cond_legacy
    const-string v1, "use_freedeck"

    const/4 v2, 0x0

    invoke-interface {v0, v1, v2}, Landroid/content/SharedPreferences;->getBoolean(Ljava/lang/String;Z)Z

    move-result v0

    if-eqz v0, :cond_esde

    const-string v0, "com.freedeck.android"

    return-object v0

    :cond_esde
    const-string v0, "org.es_de.frontend"

    return-object v0
.end method

.method private handleIntent(Landroid/content/Intent;)V
    .locals 2

    if-eqz p1, :cond_show_dialog

    const-string v0, "android.intent.category.HOME"

    invoke-virtual {p1, v0}, Landroid/content/Intent;->hasCategory(Ljava/lang/String;)Z

    move-result v0

    if-eqz v0, :cond_show_dialog

    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->getTargetPkg()Ljava/lang/String;

    move-result-object v0

    invoke-direct {p0, v0}, Llocal/gamma/freedeckhome/HomeActivity;->findTargetIntent(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object v0

    if-eqz v0, :cond_try_esde

    invoke-direct {p0, v0}, Llocal/gamma/freedeckhome/HomeActivity;->launchTarget(Landroid/content/Intent;)Z

    move-result v0

    if-eqz v0, :cond_try_esde

    return-void

    :cond_try_esde
    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->findEsdeIntent()Landroid/content/Intent;

    move-result-object v0

    if-eqz v0, :cond_try_fd

    invoke-direct {p0, v0}, Llocal/gamma/freedeckhome/HomeActivity;->launchTarget(Landroid/content/Intent;)Z

    move-result v0

    if-eqz v0, :cond_try_fd

    return-void

    :cond_try_fd
    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->findFreeDeckIntent()Landroid/content/Intent;

    move-result-object v0

    if-eqz v0, :cond_show_dialog

    invoke-direct {p0, v0}, Llocal/gamma/freedeckhome/HomeActivity;->launchTarget(Landroid/content/Intent;)Z

    move-result v0

    if-eqz v0, :cond_show_dialog

    return-void

    :cond_show_dialog
    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->showSetupDialog()V

    return-void
.end method

.method private launchTarget(Landroid/content/Intent;)Z
    .locals 1

    const v0, 0x10200000

    invoke-virtual {p1, v0}, Landroid/content/Intent;->addFlags(I)Landroid/content/Intent;

    :try_start_0
    invoke-virtual {p0, p1}, Landroid/app/Activity;->startActivity(Landroid/content/Intent;)V

    invoke-virtual {p0}, Landroid/app/Activity;->finish()V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    const/4 p1, 0x1

    return p1

    :catch_0
    const/4 p1, 0x0

    return p1
.end method

.method private dismissDialog()V
    .locals 1

    iget-object v0, p0, Llocal/gamma/freedeckhome/HomeActivity;->mDialog:Landroid/app/AlertDialog;

    if-eqz v0, :cond_done

    :try_start_0
    invoke-virtual {v0}, Landroid/app/AlertDialog;->dismiss()V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    :catch_0
    const/4 v0, 0x0

    iput-object v0, p0, Llocal/gamma/freedeckhome/HomeActivity;->mDialog:Landroid/app/AlertDialog;

    :cond_done
    return-void
.end method

.method private showSetupDialog()V
    .locals 5

    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->dismissDialog()V

    new-instance v0, Landroid/app/AlertDialog$Builder;

    invoke-direct {v0, p0}, Landroid/app/AlertDialog$Builder;-><init>(Landroid/content/Context;)V

    const-string v1, "\u684c\u9762\u5207\u6362"

    invoke-virtual {v0, v1}, Landroid/app/AlertDialog$Builder;->setTitle(Ljava/lang/CharSequence;)Landroid/app/AlertDialog$Builder;

    const/4 v1, 0x4

    new-array v1, v1, [Ljava/lang/CharSequence;

    const/4 v2, 0x0

    const-string v3, "FreeDeck"

    aput-object v3, v1, v2

    const/4 v2, 0x1

    const-string v3, "ES-DE"

    aput-object v3, v1, v2

    const/4 v2, 0x2

    const-string v3, "\u7231\u543e\u6a21\u62df\u5668"

    aput-object v3, v1, v2

    const/4 v2, 0x3

    const-string v3, "\u81ea\u5b9a\u4e49\u6a21\u62df\u5668 / \u5e94\u7528..."

    aput-object v3, v1, v2

    new-instance v2, Llocal/gamma/freedeckhome/HomeActivity$1;

    invoke-direct {v2, p0}, Llocal/gamma/freedeckhome/HomeActivity$1;-><init>(Llocal/gamma/freedeckhome/HomeActivity;)V

    invoke-virtual {v0, v1, v2}, Landroid/app/AlertDialog$Builder;->setItems([Ljava/lang/CharSequence;Landroid/content/DialogInterface$OnClickListener;)Landroid/app/AlertDialog$Builder;

    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->isThisDefaultHome()Z

    move-result v1

    if-nez v1, :cond_no_role

    const-string v1, "\u8bbe\u4e3a\u7cfb\u7edf\u9ed8\u8ba4\u684c\u9762"

    new-instance v2, Llocal/gamma/freedeckhome/HomeActivity$5;

    invoke-direct {v2, p0}, Llocal/gamma/freedeckhome/HomeActivity$5;-><init>(Llocal/gamma/freedeckhome/HomeActivity;)V

    invoke-virtual {v0, v1, v2}, Landroid/app/AlertDialog$Builder;->setPositiveButton(Ljava/lang/CharSequence;Landroid/content/DialogInterface$OnClickListener;)Landroid/app/AlertDialog$Builder;

    :cond_no_role
    const-string v1, "\u5173\u95ed"

    new-instance v2, Llocal/gamma/freedeckhome/HomeActivity$3;

    invoke-direct {v2, p0}, Llocal/gamma/freedeckhome/HomeActivity$3;-><init>(Llocal/gamma/freedeckhome/HomeActivity;)V

    invoke-virtual {v0, v1, v2}, Landroid/app/AlertDialog$Builder;->setNegativeButton(Ljava/lang/CharSequence;Landroid/content/DialogInterface$OnClickListener;)Landroid/app/AlertDialog$Builder;

    new-instance v1, Llocal/gamma/freedeckhome/HomeActivity$4;

    invoke-direct {v1, p0}, Llocal/gamma/freedeckhome/HomeActivity$4;-><init>(Llocal/gamma/freedeckhome/HomeActivity;)V

    invoke-virtual {v0, v1}, Landroid/app/AlertDialog$Builder;->setOnCancelListener(Landroid/content/DialogInterface$OnCancelListener;)Landroid/app/AlertDialog$Builder;

    invoke-virtual {v0}, Landroid/app/AlertDialog$Builder;->create()Landroid/app/AlertDialog;

    move-result-object v0

    iput-object v0, p0, Llocal/gamma/freedeckhome/HomeActivity;->mDialog:Landroid/app/AlertDialog;

    invoke-virtual {v0}, Landroid/app/AlertDialog;->show()V

    return-void
.end method


# virtual methods
.method public showCustomPicker()V
    .locals 9

    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->dismissDialog()V

    invoke-virtual {p0}, Landroid/app/Activity;->getPackageManager()Landroid/content/pm/PackageManager;

    move-result-object v0

    new-instance v1, Landroid/content/Intent;

    const-string v2, "android.intent.action.MAIN"

    invoke-direct {v1, v2}, Landroid/content/Intent;-><init>(Ljava/lang/String;)V

    const-string v2, "android.intent.category.LAUNCHER"

    invoke-virtual {v1, v2}, Landroid/content/Intent;->addCategory(Ljava/lang/String;)Landroid/content/Intent;

    const/4 v2, 0x0

    invoke-virtual {v0, v1, v2}, Landroid/content/pm/PackageManager;->queryIntentActivities(Landroid/content/Intent;I)Ljava/util/List;

    move-result-object v1

    new-instance v2, Ljava/util/ArrayList;

    invoke-direct {v2}, Ljava/util/ArrayList;-><init>()V

    new-instance v3, Ljava/util/ArrayList;

    invoke-direct {v3}, Ljava/util/ArrayList;-><init>()V

    invoke-interface {v1}, Ljava/util/List;->iterator()Ljava/util/Iterator;

    move-result-object v4

    :cond_loop
    :goto_0
    invoke-interface {v4}, Ljava/util/Iterator;->hasNext()Z

    move-result v5

    if-eqz v5, :cond_done_list

    invoke-interface {v4}, Ljava/util/Iterator;->next()Ljava/lang/Object;

    move-result-object v5

    check-cast v5, Landroid/content/pm/ResolveInfo;

    iget-object v6, v5, Landroid/content/pm/ResolveInfo;->activityInfo:Landroid/content/pm/ActivityInfo;

    iget-object v6, v6, Landroid/content/pm/ActivityInfo;->packageName:Ljava/lang/String;

    const-string v7, "local.gamma.freedeckhome"

    invoke-virtual {v7, v6}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v7

    if-nez v7, :cond_loop

    invoke-interface {v3, v6}, Ljava/util/List;->contains(Ljava/lang/Object;)Z

    move-result v7

    if-nez v7, :cond_loop

    invoke-virtual {v5, v0}, Landroid/content/pm/ResolveInfo;->loadLabel(Landroid/content/pm/PackageManager;)Ljava/lang/CharSequence;

    move-result-object v5

    invoke-interface {v2, v5}, Ljava/util/List;->add(Ljava/lang/Object;)Z

    invoke-interface {v3, v6}, Ljava/util/List;->add(Ljava/lang/Object;)Z

    goto :goto_0

    :cond_done_list
    invoke-interface {v2}, Ljava/util/List;->size()I

    move-result v4

    new-array v5, v4, [Ljava/lang/CharSequence;

    invoke-interface {v2, v5}, Ljava/util/List;->toArray([Ljava/lang/Object;)[Ljava/lang/Object;

    new-array v6, v4, [Ljava/lang/String;

    invoke-interface {v3, v6}, Ljava/util/List;->toArray([Ljava/lang/Object;)[Ljava/lang/Object;

    new-instance v7, Landroid/app/AlertDialog$Builder;

    invoke-direct {v7, p0}, Landroid/app/AlertDialog$Builder;-><init>(Landroid/content/Context;)V

    const-string v8, "\u9009\u62e9\u81ea\u5b9a\u4e49\u6a21\u62df\u5668 / \u5e94\u7528"

    invoke-virtual {v7, v8}, Landroid/app/AlertDialog$Builder;->setTitle(Ljava/lang/CharSequence;)Landroid/app/AlertDialog$Builder;

    new-instance v8, Llocal/gamma/freedeckhome/HomeActivity$2;

    invoke-direct {v8, p0, v6}, Llocal/gamma/freedeckhome/HomeActivity$2;-><init>(Llocal/gamma/freedeckhome/HomeActivity;[Ljava/lang/String;)V

    invoke-virtual {v7, v5, v8}, Landroid/app/AlertDialog$Builder;->setItems([Ljava/lang/CharSequence;Landroid/content/DialogInterface$OnClickListener;)Landroid/app/AlertDialog$Builder;

    const-string v8, "\u5173\u95ed"

    new-instance v0, Llocal/gamma/freedeckhome/HomeActivity$3;

    invoke-direct {v0, p0}, Llocal/gamma/freedeckhome/HomeActivity$3;-><init>(Llocal/gamma/freedeckhome/HomeActivity;)V

    invoke-virtual {v7, v8, v0}, Landroid/app/AlertDialog$Builder;->setNegativeButton(Ljava/lang/CharSequence;Landroid/content/DialogInterface$OnClickListener;)Landroid/app/AlertDialog$Builder;

    new-instance v0, Llocal/gamma/freedeckhome/HomeActivity$4;

    invoke-direct {v0, p0}, Llocal/gamma/freedeckhome/HomeActivity$4;-><init>(Llocal/gamma/freedeckhome/HomeActivity;)V

    invoke-virtual {v7, v0}, Landroid/app/AlertDialog$Builder;->setOnCancelListener(Landroid/content/DialogInterface$OnCancelListener;)Landroid/app/AlertDialog$Builder;

    invoke-virtual {v7}, Landroid/app/AlertDialog$Builder;->create()Landroid/app/AlertDialog;

    move-result-object v0

    iput-object v0, p0, Llocal/gamma/freedeckhome/HomeActivity;->mDialog:Landroid/app/AlertDialog;

    invoke-virtual {v0}, Landroid/app/AlertDialog;->show()V

    return-void
.end method

.method public isThisDefaultHome()Z
    .locals 3

    new-instance v0, Landroid/content/Intent;

    const-string v1, "android.intent.action.MAIN"

    invoke-direct {v0, v1}, Landroid/content/Intent;-><init>(Ljava/lang/String;)V

    const-string v1, "android.intent.category.HOME"

    invoke-virtual {v0, v1}, Landroid/content/Intent;->addCategory(Ljava/lang/String;)Landroid/content/Intent;

    invoke-virtual {p0}, Landroid/app/Activity;->getPackageManager()Landroid/content/pm/PackageManager;

    move-result-object v1

    const/high16 v2, 0x10000

    invoke-virtual {v1, v0, v2}, Landroid/content/pm/PackageManager;->resolveActivity(Landroid/content/Intent;I)Landroid/content/pm/ResolveInfo;

    move-result-object v0

    if-eqz v0, :cond_false

    iget-object v0, v0, Landroid/content/pm/ResolveInfo;->activityInfo:Landroid/content/pm/ActivityInfo;

    if-eqz v0, :cond_false

    const-string v1, "local.gamma.freedeckhome"

    iget-object v0, v0, Landroid/content/pm/ActivityInfo;->packageName:Ljava/lang/String;

    invoke-virtual {v1, v0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v0

    return v0

    :cond_false
    const/4 v0, 0x0

    return v0
.end method

.method public openHomeChooser()V
    .locals 2

    :try_start_0
    new-instance v0, Landroid/content/Intent;

    const-string v1, "android.settings.HOME_SETTINGS"

    invoke-direct {v0, v1}, Landroid/content/Intent;-><init>(Ljava/lang/String;)V

    invoke-virtual {p0, v0}, Landroid/app/Activity;->startActivity(Landroid/content/Intent;)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    :catch_0
    invoke-virtual {p0}, Landroid/app/Activity;->finish()V

    return-void
.end method

.method public selectAndLaunch(Ljava/lang/String;)V
    .locals 3

    invoke-direct {p0, p1}, Llocal/gamma/freedeckhome/HomeActivity;->findTargetIntent(Ljava/lang/String;)Landroid/content/Intent;

    move-result-object v0

    if-nez v0, :cond_found

    const-string v0, "\u672a\u5b89\u88c5\u8be5\u5e94\u7528"

    const/4 v1, 0x0

    invoke-static {p0, v0, v1}, Landroid/widget/Toast;->makeText(Landroid/content/Context;Ljava/lang/CharSequence;I)Landroid/widget/Toast;

    move-result-object v0

    invoke-virtual {v0}, Landroid/widget/Toast;->show()V

    invoke-direct {p0}, Llocal/gamma/freedeckhome/HomeActivity;->showSetupDialog()V

    return-void

    :cond_found
    const-string v1, "share_home_prefs"

    const/4 v2, 0x0

    invoke-virtual {p0, v1, v2}, Landroid/app/Activity;->getSharedPreferences(Ljava/lang/String;I)Landroid/content/SharedPreferences;

    move-result-object v1

    invoke-interface {v1}, Landroid/content/SharedPreferences;->edit()Landroid/content/SharedPreferences$Editor;

    move-result-object v1

    const-string v2, "target_pkg"

    invoke-interface {v1, v2, p1}, Landroid/content/SharedPreferences$Editor;->putString(Ljava/lang/String;Ljava/lang/String;)Landroid/content/SharedPreferences$Editor;

    move-result-object v1

    const-string v2, "com.freedeck.android"

    invoke-virtual {v2, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p1

    const-string v2, "use_freedeck"

    invoke-interface {v1, v2, p1}, Landroid/content/SharedPreferences$Editor;->putBoolean(Ljava/lang/String;Z)Landroid/content/SharedPreferences$Editor;

    move-result-object p1

    invoke-interface {p1}, Landroid/content/SharedPreferences$Editor;->apply()V

    invoke-virtual {p0}, Llocal/gamma/freedeckhome/HomeActivity;->isThisDefaultHome()Z

    move-result p1

    if-nez p1, :cond_launch

    :try_start_0
    new-instance p1, Landroid/content/Intent;

    const-string v1, "android.settings.HOME_SETTINGS"

    invoke-direct {p1, v1}, Landroid/content/Intent;-><init>(Ljava/lang/String;)V

    invoke-virtual {p0, p1}, Landroid/app/Activity;->startActivity(Landroid/content/Intent;)V

    invoke-virtual {p0}, Landroid/app/Activity;->finish()V

    return-void
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    :catch_0
    :cond_launch
    invoke-direct {p0, v0}, Llocal/gamma/freedeckhome/HomeActivity;->launchTarget(Landroid/content/Intent;)Z

    return-void
.end method

.method protected onCreate(Landroid/os/Bundle;)V
    .locals 0

    invoke-super {p0, p1}, Landroid/app/Activity;->onCreate(Landroid/os/Bundle;)V

    invoke-virtual {p0}, Landroid/app/Activity;->getIntent()Landroid/content/Intent;

    move-result-object p1

    invoke-direct {p0, p1}, Llocal/gamma/freedeckhome/HomeActivity;->handleIntent(Landroid/content/Intent;)V

    return-void
.end method

.method protected onNewIntent(Landroid/content/Intent;)V
    .locals 0

    invoke-super {p0, p1}, Landroid/app/Activity;->onNewIntent(Landroid/content/Intent;)V

    invoke-virtual {p0, p1}, Landroid/app/Activity;->setIntent(Landroid/content/Intent;)V

    invoke-direct {p0, p1}, Llocal/gamma/freedeckhome/HomeActivity;->handleIntent(Landroid/content/Intent;)V

    return-void
.end method
"""

LISTENER_1_SMALI = r""".class Llocal/gamma/freedeckhome/HomeActivity$1;
.super Ljava/lang/Object;
.source "HomeActivity.java"

# interfaces
.implements Landroid/content/DialogInterface$OnClickListener;


# instance fields
.field final synthetic this$0:Llocal/gamma/freedeckhome/HomeActivity;


# direct methods
.method constructor <init>(Llocal/gamma/freedeckhome/HomeActivity;)V
    .locals 0

    iput-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$1;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/content/DialogInterface;I)V
    .locals 1

    if-nez p2, :cond_1

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$1;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    const-string p2, "com.freedeck.android"

    invoke-virtual {p1, p2}, Llocal/gamma/freedeckhome/HomeActivity;->selectAndLaunch(Ljava/lang/String;)V

    return-void

    :cond_1
    const/4 v0, 0x1

    if-ne p2, v0, :cond_2

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$1;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    const-string p2, "org.es_de.frontend"

    invoke-virtual {p1, p2}, Llocal/gamma/freedeckhome/HomeActivity;->selectAndLaunch(Ljava/lang/String;)V

    return-void

    :cond_2
    const/4 v0, 0x2

    if-ne p2, v0, :cond_3

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$1;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    const-string p2, "com.aiwu.market"

    invoke-virtual {p1, p2}, Llocal/gamma/freedeckhome/HomeActivity;->selectAndLaunch(Ljava/lang/String;)V

    return-void

    :cond_3
    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$1;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-virtual {p1}, Llocal/gamma/freedeckhome/HomeActivity;->showCustomPicker()V

    return-void
.end method
"""

LISTENER_2_SMALI = r""".class Llocal/gamma/freedeckhome/HomeActivity$2;
.super Ljava/lang/Object;
.source "HomeActivity.java"

# interfaces
.implements Landroid/content/DialogInterface$OnClickListener;


# instance fields
.field final synthetic this$0:Llocal/gamma/freedeckhome/HomeActivity;

.field final synthetic val$pkgs:[Ljava/lang/String;


# direct methods
.method constructor <init>(Llocal/gamma/freedeckhome/HomeActivity;[Ljava/lang/String;)V
    .locals 0

    iput-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$2;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    iput-object p2, p0, Llocal/gamma/freedeckhome/HomeActivity$2;->val$pkgs:[Ljava/lang/String;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/content/DialogInterface;I)V
    .locals 1

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$2;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    iget-object v0, p0, Llocal/gamma/freedeckhome/HomeActivity$2;->val$pkgs:[Ljava/lang/String;

    aget-object p2, v0, p2

    invoke-virtual {p1, p2}, Llocal/gamma/freedeckhome/HomeActivity;->selectAndLaunch(Ljava/lang/String;)V

    return-void
.end method
"""

LISTENER_3_SMALI = r""".class Llocal/gamma/freedeckhome/HomeActivity$3;
.super Ljava/lang/Object;
.source "HomeActivity.java"

# interfaces
.implements Landroid/content/DialogInterface$OnClickListener;


# instance fields
.field final synthetic this$0:Llocal/gamma/freedeckhome/HomeActivity;


# direct methods
.method constructor <init>(Llocal/gamma/freedeckhome/HomeActivity;)V
    .locals 0

    iput-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$3;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/content/DialogInterface;I)V
    .locals 0

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$3;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-virtual {p1}, Landroid/app/Activity;->finish()V

    return-void
.end method
"""

LISTENER_4_SMALI = r""".class Llocal/gamma/freedeckhome/HomeActivity$4;
.super Ljava/lang/Object;
.source "HomeActivity.java"

# interfaces
.implements Landroid/content/DialogInterface$OnCancelListener;


# instance fields
.field final synthetic this$0:Llocal/gamma/freedeckhome/HomeActivity;


# direct methods
.method constructor <init>(Llocal/gamma/freedeckhome/HomeActivity;)V
    .locals 0

    iput-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$4;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onCancel(Landroid/content/DialogInterface;)V
    .locals 0

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$4;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-virtual {p1}, Landroid/app/Activity;->finish()V

    return-void
.end method
"""

LISTENER_5_SMALI = r""".class Llocal/gamma/freedeckhome/HomeActivity$5;
.super Ljava/lang/Object;
.source "HomeActivity.java"

# interfaces
.implements Landroid/content/DialogInterface$OnClickListener;


# instance fields
.field final synthetic this$0:Llocal/gamma/freedeckhome/HomeActivity;


# direct methods
.method constructor <init>(Llocal/gamma/freedeckhome/HomeActivity;)V
    .locals 0

    iput-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$5;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/content/DialogInterface;I)V
    .locals 0

    iget-object p1, p0, Llocal/gamma/freedeckhome/HomeActivity$5;->this$0:Llocal/gamma/freedeckhome/HomeActivity;

    invoke-virtual {p1}, Llocal/gamma/freedeckhome/HomeActivity;->openHomeChooser()V

    return-void
.end method
"""

HOME_ICON_XML = """<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="48dp" android:height="48dp"
    android:viewportWidth="48" android:viewportHeight="48">
    <path android:fillColor="#235889"
        android:pathData="M24,2 A22,22 0,1 1,24 46 A22,22 0,1 1,24 2 Z"/>
    <path android:fillColor="#FFFFFF"
        android:pathData="M24,10 L38,22 L35,25 L33,23.4 L33,36 L27,36 L27,28 L21,28 L21,36 L15,36 L15,23.4 L13,25 L10,22 Z"/>
</vector>
"""


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    if res.stdout.strip():
        print(res.stdout.strip(), flush=True)


def main() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    src_dir = WORK / "src"
    smali_pkg = src_dir / "smali" / "local" / "gamma" / "freedeckhome"
    smali_pkg.mkdir(parents=True, exist_ok=True)

    drawable = src_dir / "res" / "drawable"
    drawable.mkdir(parents=True)
    (drawable / "home_icon.xml").write_text(HOME_ICON_XML, encoding="utf-8")
    (src_dir / "apktool.yml").write_text(APKTOOL_YML, encoding="utf-8")
    (src_dir / "AndroidManifest.xml").write_text(MANIFEST_XML, encoding="utf-8")
    (smali_pkg / "HomeActivity.smali").write_text(HOME_ACTIVITY_SMALI, encoding="utf-8")
    (smali_pkg / "HomeActivity$1.smali").write_text(LISTENER_1_SMALI, encoding="utf-8")
    (smali_pkg / "HomeActivity$2.smali").write_text(LISTENER_2_SMALI, encoding="utf-8")
    (smali_pkg / "HomeActivity$3.smali").write_text(LISTENER_3_SMALI, encoding="utf-8")
    (smali_pkg / "HomeActivity$4.smali").write_text(LISTENER_4_SMALI, encoding="utf-8")
    (smali_pkg / "HomeActivity$5.smali").write_text(LISTENER_5_SMALI, encoding="utf-8")

    unsigned = WORK / "Home-unsigned.apk"
    aligned = WORK / "Home-aligned.apk"
    OUT_APK.parent.mkdir(parents=True, exist_ok=True)

    run(["java", "-jar", APKTOOL, "b", str(src_dir), "-o", str(unsigned)])
    run([ZIPALIGN, "-f", "-p", "4", str(unsigned), str(aligned)])
    run([
        "java", "-jar", APKSIGNER, "sign",
        "--ks", str(KEYSTORE),
        "--ks-key-alias", "androiddebugkey",
        "--ks-pass", "pass:android",
        "--key-pass", "pass:android",
        "--out", str(OUT_APK),
        str(aligned),
    ])
    run([ZIPALIGN, "-c", "-p", "4", str(OUT_APK)])
    run(["java", "-jar", APKSIGNER, "verify", str(OUT_APK)])
    print(f"OK built {OUT_APK} ({OUT_APK.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
