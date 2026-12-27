import org.gradle.api.tasks.testing.logging.TestExceptionFormat
import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
}

// Assinatura de release: lê android/keystore.properties (fora do Git) somente se existir.
val keystorePropsFile = rootProject.file("keystore.properties")
val keystoreProps = Properties().apply {
    if (keystorePropsFile.exists()) keystorePropsFile.inputStream().use { load(it) }
}

android {
    namespace = "com.celcampro"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.celcampro"
        minSdk = 26
        // targetSdk 35: evita as restrições de rede local que o Android 17 (API 37) aplica a quem
        // mira a API 37 ("Missing local network permission" no Galaxy S24+). O NSD do S24+ ainda
        // exige ACCESS_LOCAL_NETWORK, pedida em tempo de execução pela PrincipalActivity.
        // compileSdk 37 continua para usar FLASH_STRENGTH_LEVEL (API 35+).
        targetSdk = 35
        versionCode = 15
        versionName = "2.0.0"
    }

    signingConfigs {
        create("release") {
            if (keystorePropsFile.exists()) {
                storeFile = rootProject.file(keystoreProps.getProperty("storeFile"))
                storePassword = keystoreProps.getProperty("storePassword")
                keyAlias = keystoreProps.getProperty("keyAlias")
                keyPassword = keystoreProps.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            if (keystorePropsFile.exists()) {
                signingConfig = signingConfigs.getByName("release")
            }
            isMinifyEnabled = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        // UI em Android Views + View Binding (sem Jetpack Compose).
        viewBinding = true
        // BuildConfig.VERSION_NAME: versão atual exibida e comparada pela atualização automática.
        buildConfig = true
    }

    testOptions {
        // android.util.Log etc. viram no-op nos testes JVM (ex.: ServidorStreamTest com sockets reais).
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.testLogging {
                exceptionFormat = TestExceptionFormat.FULL
                showExceptions = true
                showCauses = true
                showStackTraces = true
            }
        }
    }

    lint {
        // Textos em português: o corretor ortográfico do lint é em inglês.
        disable += "Typos"
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.constraintlayout)
    implementation(libs.androidx.fragment.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.service)
    implementation(libs.material)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.zxing.core)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
}
