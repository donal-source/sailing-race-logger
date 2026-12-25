plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }
android {
    namespace = "ie.sailing.racelogger"
    compileSdk = 35
    defaultConfig {
        applicationId = "ie.sailing.racelogger"
        minSdk = 29
        targetSdk = 35
        versionCode = 3
        versionName = "0.1.2-alpha"
    }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}
