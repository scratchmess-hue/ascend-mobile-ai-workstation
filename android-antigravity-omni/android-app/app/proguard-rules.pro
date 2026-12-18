# Android Antigravity Omni ProGuard / R8 Rules
-keepattributes *Annotation*, Signature, InnerClasses, EnclosingMethod
-keep class com.antigravity.omni.core.model.** { *; }
-keep class rikka.shizuku.** { *; }
-keep class androidx.appfunctions.** { *; }
-keepclassmembers class * {
    @androidx.appfunctions.service.AppFunction <methods>;
}
