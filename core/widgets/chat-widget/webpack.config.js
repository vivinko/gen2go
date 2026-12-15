const path = require('path')
const DotenvWebpack = require('dotenv-webpack')
const MiniCssExtractPlugin = require('mini-css-extract-plugin')
const isProduction = process.env.NODE_ENV === 'production'

module.exports = (env, argv) => {
    return {
        mode: isProduction ? 'production' : 'development',
        entry: './src/index.tsx',
        output: {
            path: path.resolve(__dirname, 'dist'),
            filename: 'js/gen2go-chat.js',
            library: 'gen2go-chat',
            libraryTarget: 'umd',
            // フォント等の静的アセットのURL。本番ビルドでは'auto'（gen2go-chat.jsを読み込んだ
            // <script>のURLから決める）にし、配信先のホスト名をビルド時に決めなくてよいようにする。
            // 固定したい場合はCHAT_PUBLIC_PATH環境変数で指定する。
            publicPath: process.env.CHAT_PUBLIC_PATH || (isProduction ? 'auto' : '/chat/'),
        },
        module: {
            rules: [
                {
                    test: /\.tsx?$/,
                    use: [
                        {
                            loader: 'babel-loader',
                            options: {
                                presets: [
                                    '@babel/preset-env',
                                    '@babel/preset-typescript'
                                ]
                            }
                        },
                        'ts-loader'
                    ],
                    exclude: /node_modules/    
                },
                {
                    test: /\.js$/,
                    use: {
                        loader: 'babel-loader',
                        options: {
                            presets: ['@babel/preset-env']
                        }
                    },
                    exclude: /node_modules/
                },
                {
                    test: /\.scss$/,
                    use: [
                        argv.mode !== 'production' ? 'style-loader' : MiniCssExtractPlugin.loader,
                        'css-loader',
                        {
                            loader: 'sass-loader',
                            options: {
                                api: 'modern',
                                sassOptions: {
                                    quietDeps: true,
                                    // styles.scss の @import は将来のSassでなくなる。@use への書き換えは別途行う
                                    silenceDeprecations: ['import'],
                                }
                            }
                        },
                    ],
                },
            ],
        },
        resolve: {
            extensions: ['.tsx', '.ts', '.js'],
            alias: {
                Plugins: path.resolve(__dirname, 'src/plugins/')
            }
        },
        plugins: [
            // systemvars: Dockerビルド時に、.envファイルではなく環境変数（ARG ENDPOINT）でも渡せるようにする。
            // silent: .envファイルがなくても警告を出さない。
            new DotenvWebpack({ systemvars: true, silent: true }),
            new MiniCssExtractPlugin({
                filename: 'css/gen2go-chat.css',
            }),
        ],
        devServer: {
            static: {
                directory: path.join(__dirname, 'public'),
                publicPath: '/',
            },
            compress: true,
            host: "127.0.0.1",
            port: 3000,
            open: false,
            historyApiFallback: true,
        }    
    }
}