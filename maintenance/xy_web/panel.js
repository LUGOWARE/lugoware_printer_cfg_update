// Translate display strings only. Never change requests, job records or identifiers.
const xyText={"센서 대기 중 프린터 상태 또는 온도 확인 필요": ["Check printer status and temperature while waiting for the sensor", "センサー待機中にプリンターの状態と温度を確認してください", "等待传感器时请检查打印机状态和温度", "Comprueba el estado y la temperatura de la impresora mientras esperas al sensor"],
"측정 중 툴 센서 불안정": ["Unstable tool sensor during measurement", "測定中にツールセンサーが不安定です", "测量时工具传感器不稳定", "Sensor de herramienta inestable durante la medición"],
"Klipper 상태 응답 지연": ["Delayed Klipper status response", "Klipperの状態応答が遅れています", "Klipper 状态响应延迟", "Respuesta de estado de Klipper retrasada"],
"Klipper 시간 확인 필요": ["Check Klipper timing", "Klipperの時刻を確認してください", "请检查 Klipper 计时", "Comprueba la temporización de Klipper"],
"Klipper 상태 시간 동기화 실패": ["Klipper status timestamp check failed", "Klipperの状態の時刻を確認できません", "无法验证 Klipper 状态时间戳", "No se pudo verificar la marca de tiempo del estado de Klipper"],
"XY 모터 보정": ["XY motor calibration", "XYモーター補正", "XY 电机校准", "Calibración de motores XY"],
"패널 접기 또는 펼치기": ["Collapse or expand panel", "パネルを折りたたむ・展開する", "折叠或展开面板", "Contraer o expandir el panel"],
"상태 확인 중": ["Checking status", "状態を確認中", "正在检查状态", "Comprobando estado"],
"보정 툴": ["Calibration tool", "補正用ツール", "校准工具", "Herramienta de calibración"],
"시작 조건": ["Requirements", "開始条件", "启动条件", "Requisitos"],
"베드와 이동 경로가 비어 있음을 확인했습니다.": ["I confirm the bed and motion path are clear.", "ベッドと移動経路に障害物がないことを確認しました。", "我已确认热床和移动路径上没有障碍物。", "Confirmo que la cama y la trayectoria están despejadas."],
"취소": ["Cancel", "キャンセル", "取消", "Cancelar"],
"확인 후 시작": ["Confirm and start", "確認して開始", "确认并开始", "Confirmar e iniciar"],
"보정 시작": ["Start calibration", "補正開始", "开始校准", "Iniciar calibración"],
"중지 요청": ["Request stop", "停止を要求", "请求停止", "Solicitar parada"],
"이전 결과": ["Last result", "前回の結果", "上次结果", "Último resultado"],
"연결 확인 필요": ["Check connection", "接続を確認してください", "请检查连接", "Comprueba la conexión"],
"보정 진행 중": ["Calibrating", "補正中", "正在校准", "Calibrando"],
"시작 불가": ["Cannot start", "開始できません", "无法启动", "No se puede iniciar"],
"● 보정 필요": ["● Calibration required", "● 補正が必要です", "● 需要校准", "● Se requiere calibración"],
"● 보정 기준 있음": ["● Calibration saved", "● 補正基準あり", "● 已保存校准基准", "● Calibración guardada"],
"툴헤드 보조형": ["Auxiliary heater", "補助ヒーター搭載", "辅助加热型", "Calentador auxiliar"],
"표준형(구버전)": ["Standard (legacy)", "標準型（旧仕様）", "标准型（旧版）", "Estándar (versión anterior)"],
"프로필 확인 필요": ["Check machine profile", "プロファイルを確認してください", "请检查设备配置", "Revisa el perfil de la máquina"],
"표준형": ["Standard", "標準型", "标准型", "Estándar"],
"X축": ["X axis", "X軸", "X 轴", "Eje X"],
"Y축": ["Y axis", "Y軸", "Y 轴", "Eje Y"],
"구동 전류": ["Run current", "駆動電流", "运行电流", "Corriente de marcha"],
"유지 전류": ["Hold current", "保持電流", "保持电流", "Corriente de retención"],
"장착 툴 유지": ["Keep mounted tool", "装着中のツールを使用", "使用已安装的工具", "Usar la herramienta montada"],
"완료 후 원래 거치대로 복귀": ["Return to original dock when done", "完了後に元のホルダーへ戻します", "完成后放回原工具架", "Al terminar, vuelve al soporte original"],
"프린터 대기 중": ["Printer idle", "プリンター待機中", "打印机空闲", "Impresora en espera"],
"히터 꺼짐 · 냉각": ["Heaters off and cool", "ヒーター停止・冷却済み", "加热器已关闭并冷却", "Calentadores apagados y fríos"],
"중지 중": ["Stopping", "停止処理中", "正在停止", "Deteniendo"],
"XY 보정": ["XY calibration", "XY補正", "XY 校准", "Calibración XY"],
"작업 상태 확인 중": ["Checking job status", "作業状況を確認中", "正在检查任务状态", "Comprobando la tarea"],
"약 {n}분 남음": ["About {n} min left", "残り約{n}分", "约剩 {n} 分钟", "Quedan aprox. {n} min"],
"중지는 현재 동작 후 처리됩니다.": ["Stops after the current move.", "現在の動作が終わると停止します。", "当前动作结束后停止。", "Se detendrá tras el movimiento actual."],
"보정 구성 확인 필요": ["Check calibration settings", "補正設定を確認してください", "请检查校准配置", "Revisa la configuración de calibración"],
"보정 조건 확인 중…": ["Checking requirements…", "開始条件を確認中…", "正在检查启动条件…", "Comprobando requisitos…"],
"본체 응답 대기 중…": ["Waiting for printer…", "プリンターの応答待ち…", "正在等待打印机响应…", "Esperando a la impresora…"],
"장착 상태가 변경되었습니다. 다시 확인하세요.": ["Tool status changed. Check again.", "装着状態が変わりました。再確認してください。", "安装状态已改变。请重新确认。", "Ha cambiado el montaje. Vuelve a comprobarlo."],
"현재 툴을 유지합니다.": ["The mounted tool will stay in place.", "装着中のツールをそのまま使用します。", "将保留当前工具。", "Se mantendrá la herramienta actual."],
"선택한 툴을 가져와 완료 후 거치합니다.": ["The selected tool will be picked up and returned to its dock when done.", "選択したツールを装着し、完了後に元のホルダーへ戻します。", "将取用所选工具，完成后放回原工具架。", "Se recogerá la herramienta elegida y al terminar volverá a su soporte."],
"원점 복귀와 고속 이동이 시작됩니다. 기기에서 손을 떼고 현장에서 지켜보세요.": ["Homing and high-speed moves will start. Keep hands clear and stay nearby to supervise.", "原点復帰と高速移動が始まります。手を離し、その場で見守ってください。", "即将回零并高速移动。请将手移开并在现场观察。", "Se iniciarán el retorno al origen y los movimientos rápidos. Retira las manos y supervisa la impresora en persona."],
"확인 시간이 만료됐습니다.": ["Confirmation timed out.", "確認期限が切れました。", "确认已超时。", "Se agotó el tiempo de confirmación."],
"상태 갱신 중": ["Refreshing status", "状態を更新中", "正在更新状态", "Actualizando estado"],
"조회 중…": ["Loading…", "読み込み中…", "正在加载…", "Cargando…"],
"완료": ["Completed", "完了", "已完成", "Completado"],
"중지": ["Stopped", "停止", "已停止", "Detenido"],
"기존 기준 유지": ["Previous calibration retained", "前の補正基準を維持", "保留原校准基准", "Se conserva la calibración anterior"],
"오류": ["Error", "エラー", "错误", "Error"],
"집중 검사 완료": ["Focused test complete", "集中検査完了", "专项检测完成", "Prueba específica completada"],
"이전 결과가 없습니다.": ["No previous results.", "前回の結果はありません。", "暂无历史结果。", "No hay resultados anteriores."],
"현재 프린터의 직접 연결을 확인하세요.": ["Check the direct connection to this printer.", "このプリンターへの直接接続を確認してください。", "请检查与此打印机的直连。", "Comprueba la conexión directa con esta impresora."],
"선택된 기기가 바뀌었습니다.": ["Selected printer changed.", "選択中の機器が変わりました。", "所选设备已更改。", "Ha cambiado la impresora seleccionada."],
"Moonraker 인증이 필요합니다.": ["Sign in to Moonraker.", "Moonrakerの認証が必要です。", "需要 Moonraker 身份验证。", "Se requiere autenticación en Moonraker."],
"본체 보정 상태를 확인하세요.": ["Check calibration on the printer.", "本体で補正状態を確認してください。", "请在打印机上查看校准状态。", "Comprueba la calibración en la impresora."],
"응답 미확인 · 재시도 전에 본체를 확인하세요.": ["No response confirmed. Check the printer before retrying.", "応答を確認できません。再試行前に本体を確認してください。", "未确认响应。重试前请检查打印机。", "Sin respuesta confirmada. Revisa la impresora antes de reintentar."],
"기록 파일 확인 필요": ["Check the log file", "記録ファイルを確認", "请检查记录文件", "Revisa el registro"],
"응답 미확인 · 재시도 전에 본체 상태를 확인하세요.": ["No response confirmed. Check printer status before retrying.", "応答未確認。再試行前に本体の状態を確認してください。", "未确认响应。重试前请检查设备状态。", "Sin respuesta confirmada. Revisa la impresora antes de reintentar."],
"M5P 모델 정보 확인 필요": ["Check M5P model information", "M5Pの機種情報を確認", "请检查 M5P 型号", "Revisa el modelo M5P"],
"본체에서 작업 확인 중": ["Checking job on printer", "本体で作業を確認中", "正在设备上确认任务", "Comprobando la tarea en la impresora"],
"중지 요청됨 · 복원 대기": ["Stop requested · Waiting for restoration", "停止要求済み・復元待ち", "已请求停止，等待恢复", "Parada solicitada · Esperando restauración"],
"보정 작업 중": ["Calibration in progress", "補正実行中", "正在执行校准", "Calibración en curso"],
"작업 종료 미확인 · 본체 점검 필요": ["Job completion unconfirmed. Inspect printer.", "終了未確認。本体を点検してください。", "未确认任务结束。请检查设备。", "Fin de tarea sin confirmar. Revisa la impresora."],
"모터 보호 상태 확인 필요": ["Check motor protection", "モーター保護状態を確認", "请检查电机保护状态", "Revisa la protección de los motores"],
"출력·일시정지·툴 교체 종료 후 가능합니다.": ["Wait until printing, pause or tool change ends.", "印刷・一時停止・ツール交換の終了後に実行できます。", "请等待打印、暂停或换刀结束。", "Espera a que termine la impresión, la pausa o el cambio de herramienta."],
"툴 번호와 센서를 본체에서 확인하세요.": ["Check the tool number and sensor on the printer.", "本体でツール番号とセンサーを確認してください。", "请在设备上检查工具编号和传感器。", "Comprueba el número de herramienta y el sensor en la impresora."],
"히터와 센서를 확인하고 충분히 식혀 주세요.": ["Check heaters and sensors. Allow them to cool fully.", "ヒーターとセンサーを確認し、十分に冷ましてください。", "请检查加热器和传感器，待其充分冷却。", "Revisa los calentadores y sensores. Deja que se enfríen por completo."],
"작업 종료": ["Job ended", "作業終了", "任务结束", "Tarea finalizada"],
"종료 후 30초 동안 재시작 대기": ["Wait 30 s after completion to restart", "終了後30秒間は再開できません", "结束后请等待 30 秒再启动", "Espera 30 s tras finalizar para reiniciar"],
"툴과 이동 경로 확인 필요": ["Check tool and motion path", "ツールと移動経路を確認", "请检查工具和移动路径", "Revisa la herramienta y la trayectoria"],
"장착 툴이 다릅니다.": ["Mounted tool differs.", "装着ツールが異なります。", "已安装的工具不符。", "La herramienta montada no coincide."],
"이미 확인 중입니다.": ["Check already in progress.", "確認中です。", "正在确认。", "Comprobación en curso."],
"본체 상태 확인 필요": ["Check printer status", "本体の状態を確認", "请检查设备状态", "Revisa el estado de la impresora"],
"툴 번호 또는 복귀 경로 확인 필요": ["Check tool number or return path", "ツール番号または復帰経路を確認", "请检查工具编号或返回路径", "Revisa el número de herramienta o la ruta de regreso"],
"시작 전 중지 요청으로 확인 취소": ["Cancelled before starting at your request", "停止要求により開始前にキャンセルしました", "已按停止请求在启动前取消", "Cancelado antes del inicio por solicitud de parada"],
"중지 요청으로 확인 취소": ["Confirmation cancelled by stop request", "停止要求により確認を中止", "停止请求已取消确认", "La solicitud de parada canceló la confirmación"],
"이미 처리 중입니다.": ["Already processing.", "処理中です。", "正在处理。", "Ya se está procesando."],
"확인 만료 · 처음부터 다시 확인하세요.": ["Confirmation expired. Repeat the checks.", "確認期限切れ。最初から確認してください。", "确认已过期。请重新检查。", "Confirmación caducada. Repite las comprobaciones."],
"중지 확인 필요": ["Confirm stop", "停止を確認", "请确认停止", "Confirma la parada"],
"보정 완료": ["Calibration complete", "補正完了", "校准完成", "Calibración completada"],
"거치대로 이동 준비": ["Preparing to approach dock", "ホルダーへ移動準備中", "准备移向工具架", "Preparando traslado al soporte"],
"도킹 완료 · 결합 확인 중": ["Tool mounted · Checking attachment", "装着完了・接続を確認中", "已安装，正在确认连接", "Herramienta montada · Verificando acoplamiento"],
"XYZ 원점을 확인하고 있습니다.": ["Checking XYZ home positions.", "XYZ原点を確認中です。", "正在检查 XYZ 原点。", "Comprobando los orígenes XYZ."],
"Z20 안전거리를 확보하고 있습니다.": ["Establishing Z20 clearance.", "Z20の安全距離を確保中です。", "正在确保 Z20 安全间距。", "Estableciendo la distancia de seguridad Z20."],
"XY 복구 조건 확인": ["Checking XY recovery conditions", "XY復帰条件を確認中", "检查 XY 恢复条件", "Verificando condiciones de recuperación XY"],
"축별 감도 선정": ["Selecting sensitivity per axis", "各軸の感度を選択中", "正在选择各轴灵敏度", "Seleccionando sensibilidad por eje"],
"검증 결과 확인": ["Checking validation results", "検証結果を確認中", "检查验证结果", "Verificando resultados"],
"원래 거치대로 복귀 중": ["Returning to original dock", "元のホルダーに復帰中", "正在返回原工具架", "Volviendo al soporte original"],
"보정값 저장": ["Saving calibration", "補正値を保存中", "保存校准值", "Guardando calibración"],
"현재 동작 후 중지": ["Stopping after current move", "現在の動作後に停止", "当前动作结束后停止", "Parada tras el movimiento actual"],
"복원 대기": ["Waiting for restoration", "復元待ち", "等待恢复", "Esperando restauración"],
"시작 중": ["Starting", "開始中", "正在启动", "Iniciando"],
"실행 중인 작업 없음": ["No active job", "実行中の作業なし", "没有运行中的任务", "Sin tarea activa"],
"측정할 툴을 선택하세요.": ["Select a tool to measure.", "測定するツールを選択してください。", "请选择要测量的工具。", "Elige la herramienta que deseas medir."],
"현재 장착된 툴을 유지합니다.": ["Keeping the mounted tool.", "装着中のツールを維持します。", "保留已安装的工具。", "Se mantiene la herramienta montada."],
"검증된 장착 및 파킹 경로 없음": ["No verified pickup and return path", "確認済みの着脱経路がありません", "无已验证的取放路径", "No hay ruta verificada de recogida y retorno"],
"시작 조건 재확인": ["Rechecking requirements", "開始条件を再確認中", "重新检查启动条件", "Revisando requisitos"],
"검증 부족 · 기존 기준 유지, 장착 상태 확인": ["Insufficient validation. Previous calibration retained. Check attachment.", "検証不足。以前の基準を維持します。装着状態を確認してください。", "验证不足。保留原校准基准，请检查安装状态。", "Verificación insuficiente. Se conserva la calibración anterior. Revisa el montaje."],
"후속 이동 차단": ["Further moves blocked", "以降の移動を禁止", "后续移动已阻止", "Movimientos posteriores bloqueados"],
"복원 상태 확인 필요": ["Check restoration status", "復元状態を確認", "请检查恢复状态", "Verifica la restauración"],
"추가 이동 금지": ["Do not move further", "これ以上移動しないでください", "请勿继续移动", "No realices más movimientos"],
"이동 잠금": ["Motion locked", "移動ロック中", "移动已锁定", "Movimiento bloqueado"],
"후보 선별": ["Screening candidates", "候補を選別中", "筛选候选值", "Selección de candidatos"],
"직선": ["Straight line", "直線", "直线", "Recta"],
"대각선": ["Diagonal", "対角線", "对角线", "Diagonal"],
"지그재그": ["Zigzag", "ジグザグ", "锯齿形", "Zigzag"],
"짧은 대각선": ["Short diagonal", "短い対角線", "短对角线", "Diagonal corta"],
"사각형": ["Rectangle", "長方形", "矩形", "Rectángulo"],
"큰 원": ["Large circle", "大円", "大圆", "Círculo grande"],
"중간 원": ["Medium circle", "中円", "中圆", "Círculo mediano"],
"작은 원": ["Small circle", "小円", "小圆", "Círculo pequeño"],
"8자": ["Figure 8", "8の字", "8 字形", "Figura en 8"],
"후보 제외": ["Candidate excluded", "候補から除外", "排除候选值", "Candidato descartado"],
"측정 품질 미달": ["Insufficient measurement quality", "測定品質不足", "测量质量不足", "Calidad de medición insuficiente"],
"12속도 교차 검증 통과 최저 SGT": ["Lowest SGT validated at 12 speeds", "12速度での検証に合格した最小SGT", "通过 12 档速度交叉验证的最低 SGT", "SGT mínimo validado a 12 velocidades"],
"XY 홈": ["XY homing", "XY原点復帰", "XY 回零", "Origen XY"],
"원문": ["Original", "原文", "原文", "Original"],
"후속 이동 취소": ["Further moves cancelled", "以降の移動を中止", "后续移动已取消", "Movimientos posteriores cancelados"],
"툴 번호 오류": ["Invalid tool number", "ツール番号エラー", "工具编号错误", "Número de herramienta incorrecto"],
"툴 선택 필요": ["Select a tool", "ツールを選択してください", "请选择工具", "Elige una herramienta"],
"거치대 범위 확인 필요": ["Check dock limits", "ホルダーの範囲を確認", "请检查工具架范围", "Revisa los límites del soporte"],
"선택 툴과 원래 거치대 복귀 옵션 확인 필요": ["Check selected tool and return option", "選択ツールと元のホルダーへの復帰設定を確認", "请检查所选工具和返回原工具架的选项", "Revisa la herramienta elegida y el retorno al soporte"],
"장착 상태 변경 또는 툴 미선택": ["Mount changed or no tool selected", "装着状態が変化したかツール未選択です", "安装状态已改变或未选择工具", "Cambió el montaje o falta elegir herramienta"],
"장착 상태 변경 · 툴을 다시 확인하세요.": ["Mount changed. Check the tool again.", "装着状態が変わりました。ツールを再確認してください。", "安装状态已改变。请重新检查工具。", "Cambió el montaje. Revisa la herramienta."],
"대기 상태에서만 가능합니다": ["Printer must be idle", "待機中のみ実行できます", "仅可在空闲状态操作", "La impresora debe estar en espera"],
"히터 목표 0°C · 노즐 80°C 미만 · 베드 50°C 미만 필요": ["Set heater targets to 0°C. Nozzle must be below 80°C and bed below 50°C.", "ヒーター目標0°C、ノズル80°C未満、ベッド50°C未満が必要です", "加热目标须为 0°C，喷嘴低于 80°C，热床低于 50°C", "Objetivos a 0°C, boquilla por debajo de 80°C y cama por debajo de 50°C"],
"지원하지 않는 SGT 보정": ["Unsupported SGT calibration", "未対応のSGT補正", "不支持的 SGT 校准", "Calibración SGT no compatible"],
"드라이버 기준 설정 확인 필요": ["Check driver baseline", "ドライバーの基準設定を確認", "请检查驱动器基准设置", "Revisa la configuración base del controlador"],
"툴 교체 완료 후 다시 확인하세요.": ["Check again after the tool change.", "ツール交換後に再確認してください。", "请在换刀后重新确认。", "Vuelve a comprobarlo tras el cambio de herramienta."],
"툴 번호와 장착 센서 불일치": ["Tool number and mount sensor disagree", "ツール番号と装着センサーが一致しません", "工具编号与安装传感器不一致", "El número de herramienta y el sensor no coinciden"],
"장착 툴이 변경되었습니다. 실제 장착 툴을 다시 확인하세요.": ["Mounted tool changed. Check which tool is attached.", "装着ツールが変わりました。実際のツールを再確認してください。", "工具已更改。请重新确认已安装的工具。", "Cambió la herramienta. Comprueba cuál está montada."],
"이동 설정 확인 필요": ["Check motion settings", "移動設定を確認", "请检查移动设置", "Revisa la configuración de movimiento"],
"시험 범위 확인 필요": ["Check test range", "試験範囲を確認", "请检查测试范围", "Revisa el rango de prueba"],
"잠금 또는 툴 센서 변경": ["Lock or tool sensor changed", "ロックまたはツールセンサーが変化", "锁定或工具传感器状态改变", "Cambió el bloqueo o el sensor de herramienta"],
"도킹 범위 또는 센서 확인 필요": ["Check docking range or sensor", "装着範囲またはセンサーを確認", "请检查对接范围或传感器", "Revisa la zona de acoplamiento o el sensor"],
"출력 감시 잠금 또는 상태 확인 필요": ["Check print monitoring lock or status", "印刷監視のロックまたは状態を確認", "请检查打印监控锁定或状态", "Revisa el bloqueo o el estado de supervisión"],
"장착 툴 선택 오류": ["Mounted tool selection error", "装着ツール選択エラー", "已安装工具选择错误", "Error al elegir la herramienta montada"],
"XY 전류 설정 재확인 필요": ["Recheck XY current settings", "XY電流設定を再確認", "请复查 XY 电流设置", "Revisa la corriente XY"],
"전체 보정 필요": ["Full calibration required", "全体補正が必要です", "需要完整校准", "Se requiere calibración completa"],
"검증 미달": ["Validation failed", "検証不合格", "验证未通过", "Verificación fallida"],
"기준 설정 변경": ["Baseline settings changed", "基準設定が変更されました", "基准设置已更改", "Cambió la configuración base"],
"보정 이상 신호": ["Abnormal calibration signal", "補正信号異常", "校准信号异常", "Señal de calibración anómala"],
"검증 구간 부족": ["Not enough validated segments", "検証区間不足", "验证区段不足", "Faltan tramos verificados"],
"SGT 적용 실패": ["Failed to apply SGT", "SGTの適用失敗", "SGT 应用失败", "No se pudo aplicar SGT"],
"직선 측정 이상": ["Linear measurement anomaly", "直線測定異常", "直线测量异常", "Medición lineal anómala"],
"첫 부하 신호 이후 정상 표본 부족": ["Too few normal samples after the first load signal", "最初の負荷信号後の正常サンプル不足", "首次负载信号后正常样本不足", "Faltan muestras normales tras la primera señal de carga"],
"이동 정지": ["Motion stopped", "移動停止", "移动已停止", "Movimiento detenido"],
"XY 홈 및 중앙 복귀 확인": ["XY homing and return to center verified", "XY原点復帰と中央復帰を確認", "已确认 XY 回零及返回中心", "Origen XY y retorno al centro verificados"],
"다음 후보 검증": ["Verifying next candidate", "次の候補を検証", "验证下一个候选值", "Verificando siguiente candidato"],
"이상 기록 잠금. 현장 점검 필요": ["Fault lock. On-site inspection required.", "異常ロック。現場で点検してください。", "故障锁定。需要现场检查。", "Bloqueo por fallo. Se requiere inspección presencial."],
"이상 기록 잠금": ["Fault lock", "異常ロック", "故障锁定", "Bloqueo por fallo"],
"SGT 및 모드 복원 확인 필요": ["Verify SGT and mode restoration", "SGTとモードの復元を確認", "请确认 SGT 和模式恢复", "Verifica la restauración de SGT y modo"],
"TMC5160 Cartesian 전용": ["TMC5160 Cartesian only", "TMC5160直交機専用", "仅限 TMC5160 直角坐标机型", "Solo para cartesianas con TMC5160"],
"장착 툴 확인 필요": ["Check mounted tool", "装着ツールを確認", "检查已安装的工具", "Comprueba la herramienta montada"],
"T1과 유효한 공통 보정 필요": ["T1 and valid shared calibration required", "T1と有効な共通補正が必要です", "需要 T1 和有效的共用校准", "Se requiere T1 y una calibración común válida"],
"기존 T1 감도와 구동 모드 확인 필요": ["Check T1 sensitivity and drive mode", "既存のT1感度と駆動モードを確認", "检查原 T1 灵敏度和驱动模式", "Verifica la sensibilidad y el modo de T1"],
"이전 좌표의 측정 기록은 재개할 수 없습니다. 새 보정을 시작하세요.": ["Cannot resume with old coordinates. Start a new calibration.", "以前の座標では再開できません。新たに補正してください。", "旧坐标的测量记录无法继续。请重新校准。", "No se puede continuar con las coordenadas anteriores. Inicia otra calibración."],
"저속 점검은 장착 T2 전용": ["Low-speed test requires T2 mounted", "低速点検にはT2の装着が必要です", "低速检查仅限已安装的 T2", "La prueba lenta requiere T2 montada"],
"툴 센서 변경": ["Tool sensor changed", "ツールセンサー変化", "工具传感器状态变化", "Cambio del sensor de herramienta"],
"툴 센서 변화": ["Tool sensor changed", "ツールセンサー変化", "工具传感器状态变化", "Cambio del sensor de herramienta"],
"원점 확인 중 툴 또는 설정 변경": ["Tool or settings changed while homing", "原点確認中にツールまたは設定が変化", "回零时工具或设置改变", "Cambio de herramienta o ajustes durante el retorno al origen"],
"기존 기준 변경 확인 필요": ["Check baseline changes", "基準の変更を確認", "检查基准变化", "Revisa los cambios de referencia"],
"T1 장착 확인 필요": ["Check that T1 is mounted", "T1の装着を確認", "请确认已安装 T1", "Comprueba el montaje de T1"],
"잘못된 옵션": ["Invalid option", "無効なオプション", "选项无效", "Opción no válida"],
"도킹 경로 불일치": ["Docking path mismatch", "装着経路不一致", "对接路径不符", "La ruta de acoplamiento no coincide"],
"COOLCONF 설정 확인 필요": ["Check COOLCONF settings", "COOLCONF設定を確認", "检查 COOLCONF 设置", "Revisa COOLCONF"],
"StealthChop 고정 상태입니다. SpreadCycle 필요": ["StealthChop is locked. SpreadCycle required.", "StealthChop固定中。SpreadCycleが必要です。", "StealthChop 已锁定。需要 SpreadCycle。", "StealthChop fijo. Se requiere SpreadCycle."],
"XYZ 홈 확인 필요": ["Check XYZ homing", "XYZ原点復帰を確認", "请确认 XYZ 回零", "Verifica el origen XYZ"],
"XY 원점 미확인 · Z 안전거리 부족": ["XY home unverified and insufficient Z clearance", "XY原点未確認・Z安全距離不足", "XY 原点未确认，Z 安全距离不足", "Origen XY sin confirmar y distancia Z insuficiente"],
"Z 안전거리 부족": ["Insufficient Z clearance", "Z安全距離不足", "Z 安全距离不足", "Distancia Z insuficiente"],
"Z 안전거리 도달 확인 실패": ["Z clearance not verified", "Z安全距離を確認できません", "无法确认 Z 安全间距", "No se pudo verificar la distancia Z"],
"Z 안전거리 자동 확보 불가. 위치, 오프셋 및 이동 한계 확인": ["Cannot establish Z clearance automatically. Check position, offsets and travel limits.", "Z安全距離を自動確保できません。位置、オフセット、移動限界を確認してください。", "无法自动确保 Z 安全距离。请检查位置、偏移和移动限位。", "No se puede obtener automáticamente la distancia Z. Revisa posición, desfases y límites."],
"Z 이동 중 툴 또는 설정 변경": ["Tool or settings changed during Z travel", "Z移動中にツールまたは設定が変化", "Z 移动时工具或设置改变", "Cambio de herramienta o ajustes durante el movimiento Z"],
"재개 기록 이상": ["Invalid resume record", "再開記録異常", "继续记录异常", "Registro de reanudación no válido"],
"직선 기록 변경": ["Linear record changed", "直線記録変更", "直线记录改变", "Cambió el registro lineal"],
"재개용 직선 기록 이상": ["Invalid linear resume data", "再開用直線記録異常", "继续用直线记录异常", "Datos lineales de reanudación no válidos"],
"재개할 툴 또는 설정 불일치": ["Resume tool or settings mismatch", "再開ツールまたは設定不一致", "继续时工具或设置不符", "La herramienta o la configuración no coincide"],
"재개 후보 확인 필요": ["Check resume candidate", "再開候補を確認", "检查继续测量候选值", "Verifica el candidato de reanudación"],
"검사 후 설정 확인 필요": ["Check settings after test", "検査後の設定を確認", "测试后请检查设置", "Verifica los ajustes tras la prueba"],
"SpreadCycle 전환 실패": ["Could not switch to SpreadCycle", "SpreadCycle切替失敗", "切换 SpreadCycle 失败", "Error al cambiar a SpreadCycle"],
"저속 검사 설정 확인": ["Check low-speed test settings", "低速検査設定を確認", "检查低速测试设置", "Revisa la prueba a baja velocidad"],
"저속 측정 확인 필요": ["Check low-speed measurements", "低速測定を確認", "检查低速测量", "Verifica la medición a baja velocidad"],
"직선 기준 변경": ["Linear baseline changed", "直線基準変更", "直线基准改变", "Cambió la referencia lineal"],
"반복 부하 또는 복귀 조건 미달": ["Repeated load or return conditions not met", "負荷の繰り返しまたは復帰条件未達", "重复负载或不满足返回条件", "Carga repetida o retorno no permitido"],
"감도 적용 실패": ["Sensitivity setting failed", "感度適用失敗", "灵敏度应用失败", "Error al aplicar la sensibilidad"],
"다음 구간 예약 지연": ["Next segment scheduling delayed", "次区間の予約遅延", "下一区段调度延迟", "Retraso al programar el siguiente tramo"],
"독립 검증 감도 불일치": ["Independent sensitivity check mismatch", "独立検証の感度不一致", "独立验证灵敏度不符", "Discrepancia de sensibilidad en la verificación independiente"],
"복구 중 감도 또는 모드 변경": ["Sensitivity or mode changed during recovery", "復旧中に感度またはモードが変化", "恢复时灵敏度或模式改变", "Cambio de sensibilidad o modo durante la recuperación"],
"복원 확인 실패": ["Could not verify restoration", "復元確認失敗", "恢复确认失败", "No se pudo verificar la restauración"],
"복합 경로 불완전": ["Incomplete complex path", "複合経路未完了", "复合路径不完整", "Trayectoria compleja incompleta"],
"복합 경로 설정 변경": ["Complex path settings changed", "複合経路設定変更", "复合路径设置改变", "Cambió la configuración de la trayectoria compleja"],
"선정값 저속 이상 신호": ["Abnormal low-speed signal at selected value", "選択値で低速信号異常", "所选值出现低速异常信号", "Señal anómala a baja velocidad con el valor elegido"],
"이동 시각 불일치": ["Motion timing mismatch", "移動時刻不一致", "移动时间不符", "Desajuste temporal del movimiento"],
"이상 신호 동반 · 재측정 차단": ["Abnormal signal. Remeasurement blocked.", "異常信号のため再測定禁止", "信号异常，已阻止重新测量", "Señal anómala. Repetición bloqueada."],
"장착 상태 변경": ["Mount status changed", "装着状態変更", "安装状态已变化", "Cambió el montaje"],
"장착된 T1 전용 검사": ["Test requires T1 mounted", "装着済みT1専用検査", "仅限装有 T1 时测试", "La prueba requiere T1 montada"],
"재개 감도 불일치": ["Resume sensitivity mismatch", "再開感度不一致", "继续时灵敏度不符", "No coincide la sensibilidad al reanudar"],
"재개 구간 누락": ["Missing resume segment", "再開区間欠落", "缺少继续区段", "Falta un tramo de reanudación"],
"재개 조건 또는 기존 설정 불일치": ["Resume conditions or settings mismatch", "再開条件または設定不一致", "继续条件或原设置不符", "No coinciden las condiciones o ajustes de reanudación"],
"재개 표본 확인 필요": ["Check resume samples", "再開サンプルを確認", "检查继续测量样本", "Revisa las muestras de reanudación"],
"저속 측정 포화": ["Low-speed measurement saturated", "低速測定飽和", "低速测量饱和", "Medición a baja velocidad saturada"],
"직선 이동 시간 또는 가속도 확인 필요": ["Check linear travel time or acceleration", "直線移動時間または加速度を確認", "检查直线移动时间或加速度", "Revisa el tiempo o la aceleración lineal"],
"직선 측정 시간 초과": ["Linear measurement timed out", "直線測定タイムアウト", "直线测量超时", "Medición lineal agotó el tiempo"],
"집중 검사 중 드라이버 변경": ["Driver changed during focused test", "集中検査中にドライバー変更", "专项检查时驱动器改变", "Cambio de controlador en prueba específica"],
"측정 중 설정 변경": ["Settings changed during measurement", "測定中に設定変更", "测量期间设置改变", "Cambio de ajustes durante la medición"],
"부하 이상": ["Abnormal load", "負荷異常", "负载异常", "Carga anómala"],
"부하 이상 의심. 후속 이동 차단": ["Suspected abnormal load. Further moves blocked.", "負荷異常の疑い。以降の移動は禁止です。", "疑似负载异常。已阻止后续移动。", "Posible carga anómala. Bloqueados los movimientos posteriores."],
"출발 표본 없음": ["No initial sample", "開始サンプルなし", "无起始样本", "Sin muestra inicial"]}
function xyLanguage(){
  const app=document.getElementById('app')
  const locale=(app?.__vue__?.$i18n||app?.__vue_app__?.config?.globalProperties?.$i18n)?.locale
  const raw=locale?.value||locale||document.documentElement.lang||navigator.language||'en'
  const code=String(raw).toLowerCase().split(/[-_]/)[0]
  return ({ja:'ja',jp:'ja',zh:'zh',ko:'ko',es:'es'})[code]||'en'
}
function xyTranslate(lang,source){
  const pos=['ko','en','ja','zh','es'].indexOf(lang)
  const lookup=s=>Object.prototype.hasOwnProperty.call(xyText,s)?xyText[s][pos-1]:undefined
  function part(s){
    if(!pos||!/[가-힣]/.test(s))return s
    const exact=lookup(s)
    if(exact)return exact
    const tool=s.match(/^(T[1-4] )(.+)$/)
    if(tool)return tool[1]+part(tool[2])
    if(s.includes(' · '))return s.split(' · ').map(part).join(' · ')
    const stage=s.match(/^(.+?) ([-+]?\d.*)$/)
    if(stage&&lookup(stage[1])&&!/[가-힣]/.test(stage[2]))return lookup(stage[1])+' '+stage[2]
    return lookup('원문')+' — '+s
  }
  return String(source??'').split('\n').map(part).join('\n')
}

// M5P only. Keep the renderer independent from its transport.
function renderXY(host, api, name) {
  let language=xyLanguage(),lastReport
  const tr=s=>xyTranslate(language,s)
  const ui=host.attachShadow({mode:'open'})
  const paths={
    motor:'M4 4h16v16H4z M8 12a4 4 0 1 0 8 0 4 4 0 1 0-8 0 M8 2v2m8-2v2M8 20v2m8-2v2',
    clock:'M3 11a9 9 0 1 1 2 7 M3 5v6h6 M12 7v6l4 2',
    play:'M6 4v16l13-8z', down:'M6 9l6 6 6-6',ok:'M4 12l5 5L20 6',stop:'M5 5h14v14H5z'
  }
  const icon=k=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[k]}"/></svg>`
  ui.innerHTML=`<style>
    :host{display:block;font:inherit;color:#f4f4f4;background:#222;border-radius:5px;box-shadow:0 2px 5px #0005;overflow:hidden;container-type:inline-size}
    *{box-sizing:border-box} [hidden]{display:none!important} svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:2;stroke-linejoin:round;flex:none}
    button,label,.line,.checks,header,.actions,#motors>div{display:flex;align-items:center;gap:9px}
    button{font:inherit;font-size:0.875rem;font-weight:500;justify-content:center;min-height:39px;background:transparent;border:1px solid #666;color:inherit;border-radius:4px;cursor:pointer}
    button:hover:not(:disabled){background:#ffffff12}button:disabled{opacity:.46;cursor:default}
    header{background:#2e2e2e;padding:0 16px;font-weight:400;font-size:1.25rem;line-height:1.5;height:48px;gap:8px}header>svg{width:24px;height:24px}
    #fold{border:0;margin-left:auto;width:35px}#fold[aria-expanded=false]{transform:rotate(-90deg)}
    #body{padding:16px 19px 18px}.line{justify-content:space-between;flex-wrap:wrap}
    #badge{color:#ffcb55;font-weight:600}#badge.good,.tick{color:#63d9a0}
    small,#model,.muted{font-size:13px;color:#bdbdbd}#model{text-align:right}
    #motors{margin:13px 0;border-block:1px solid #424242;padding:9px 0;display:grid;gap:7px;font-variant-numeric:tabular-nums}
    #motors>div{justify-content:space-between}#motors b{font-weight:600}
    #tools{display:grid;grid-template-columns:repeat(4,1fr);gap:7px;margin:9px 0 14px}
    [aria-pressed=true]{border-color:#ff6365;background:#f443361c;color:#ff7476}
    .checks{margin:7px 0;flex-wrap:wrap;gap:5px 20px}.checks span{display:flex;align-items:center;gap:5px}
    .tick{border-radius:100%;border:1px solid;display:inline-flex;padding:1px}.tick svg{width:13px;height:13px;stroke-width:3}
    label{cursor:pointer}input{accent-color:#ef4549;width:18px;height:18px;margin:0}
    .actions{margin-top:16px}.actions button{flex:1}.primary,#stop{background:#e44246;border-color:#e44246;color:white;flex:1.5!important}
    .primary:hover:not(:disabled),#stop:hover:not(:disabled){background:#f65457} .primary svg,#stop svg{fill:currentColor}
    #message{color:#ffd083;margin-top:10px;overflow-wrap:anywhere}#message:empty{display:none}
    #review,#report{background:#191919;padding:13px;border-left:3px solid #ffbb56;margin-top:14px;overflow-wrap:anywhere;white-space:pre-line}
    #report{border-color:#aaa;max-height:240px;overflow:auto}
    progress{width:100%;height:11px;accent-color:#ef4b50;margin:12px 0}
    #detail{overflow-wrap:anywhere}#percent{color:#ff777a;font-size:19px}
    @container(max-width:380px){#body{padding:12px}.checks,.actions,#motors,.muted,label,small,#model{font-size:12px}.actions{gap:6px}.actions button{gap:4px}#motors>div{gap:3px}}
    @container(max-width:300px){#motors small{display:block}.actions{flex-direction:column}.actions button{width:100%}}
    #body,header{overflow-wrap:anywhere}
    header{height:auto;min-height:48px}
    button{padding:6px;min-width:0;white-space:normal}
    #fold{flex:none}
    #motors>div{display:grid;grid-template-columns:auto 1fr 1fr;gap:6px;align-items:center}
    #motors span{text-align:right}
    #motors em{font-style:normal;white-space:nowrap;display:inline-block}
    @container(max-width:510px){#motors small{display:block}.actions button{line-height:1.25}}
    @container(max-width:365px){.actions{flex-direction:column}.actions button{width:100%}header{font-size:1.05rem}}
  </style>
  <header>${icon('motor')} <span data-word="XY 모터 보정">XY 모터 보정</span><button id="fold" aria-label="패널 접기 또는 펼치기" aria-expanded="true">${icon('down')}</button></header>
  <div id="body">
    <div class="line"><span id="badge">상태 확인 중</span><span id="model"></span></div>
    <div id="motors"></div>
    <div id="idle">
      <div class="line"><b><span data-word="보정 툴">보정 툴</span></b><small id="mode"></small></div>
      <div id="tools">${[1,2,3,4].map(i=>`<button disabled id="T${i}">T${i}</button>`).join('')}</div>
      <b><span data-word="시작 조건">시작 조건</span></b>
      <div class="checks"><span id="standby"></span><span id="cold"></span></div>
      <label><input id="clear" type="checkbox" disabled><span data-word="베드와 이동 경로가 비어 있음을 확인했습니다.">베드와 이동 경로가 비어 있음을 확인했습니다.</span></label>
      <div id="review" hidden><span id="summary"></span><div class="actions"><button id="cancel"><span data-word="취소">취소</span></button><button id="accept" class="primary"><span data-word="확인 후 시작">확인 후 시작</span></button></div></div>
    </div>
    <div id="running" hidden>
      <div class="line"><b id="phase"></b><b id="percent"></b></div>
      <progress max="100" id="bar"></progress><div id="detail"></div><small id="eta"></small>
    </div>
    <div id="message" role="status"></div>
    <div class="actions"><button id="start" class="primary" disabled>${icon('play')}<span data-word="보정 시작">보정 시작</span></button><button id="stop" hidden>${icon('stop')}<span data-word="중지 요청">중지 요청</span></button><button id="history">${icon('clock')}<span data-word="이전 결과">이전 결과</span></button></div>
    <div id="report" hidden></div>
  </div>`
  const $=id=>ui.getElementById(id)
  const set=(id,v)=>{$(id).textContent=v}
  let state,stopSerial=0,launching=false,stopPending=false,selected='T1',ticket,pending=false,serial=0,timer,expires,notice='',since=0
  const reset=()=>{ticket=null;clearTimeout(expires);$('clear').checked=false}
  const amp=v=>Number.isFinite(v)?v.toFixed(2)+' A':'—'
  const tick=ok=>ok?`<i class="tick">${icon('ok')}</i>`:'○'
  function report(h){
    if(typeof h==='string')return tr(h)
    const labels={done:'완료',stopped:'중지',held:'기존 기준 유지',error:'오류',focus_done:'집중 검사 완료'}
    return [h.time,h.tool,tr(labels[h.outcome]||h.outcome)].filter(Boolean).join(' · ')+
      '\n'+tr(h.message||'이전 결과가 없습니다.')+
      ['alerts','diagnostics','notes'].flatMap(k=>Array.isArray(h[k])?h[k]:[]).slice(0,10)
        .map(v=>'\n• '+tr(typeof v==='string'?v:JSON.stringify(v))).join('')
  }
  function localize(){
    host.lang=language
    for(const node of ui.querySelectorAll('[data-word]'))node.textContent=tr(node.dataset.word)
    $('fold').setAttribute('aria-label',tr('패널 접기 또는 펼치기'))
    if(lastReport)set('report',report(lastReport))
  }
  function draw(){
    const s=state||{}, j=s.job||{}, busy=!!s.busy
    const locked=!state||busy||!!s.blocked||pending
    const need=s.guard==='needs_calibration'
    set('badge',tr(!state?'연결 확인 필요':busy?'보정 진행 중':s.blocked?'시작 불가':need?'● 보정 필요':'● 보정 기준 있음'))
    $('badge').className=state&&!busy&&!s.blocked&&!need?'good':''
    set('model',state?`FLEX4 ${s.model} · ${tr(s.profile==='invalid'?'프로필 확인 필요':s.profile==='w_legacy'?'표준형(구버전)':s.aux?'툴헤드 보조형':'표준형')}`:'')
    $('motors').innerHTML=['X','Y'].map((a,i)=>{
      const m=s.currents?.[i]||{}
      return `<div><b>${tr(a+'축')}</b><span><small>${tr('구동 전류')}</small> <em>${amp(m.run_current)}</em></span><span><small>${tr('유지 전류')}</small> <em>${amp(m.hold_current)}</em></span></div>`
    }).join('')
    $('idle').hidden=$('start').hidden=busy
    $('running').hidden=$('stop').hidden=!busy
    if(s.mounted && !busy)selected=s.mounted
    set('mode',tr(s.mounted?'장착 툴 유지':'완료 후 원래 거치대로 복귀'))
    for(const b of $('tools').children){
      b.disabled=locked||!!ticket||!!s.mounted
      b.setAttribute('aria-pressed',String(b.id===selected))
    }
    $('standby').innerHTML=tick(s.idle)+tr('프린터 대기 중')
    $('cold').innerHTML=tick(s.cold)+tr('히터 꺼짐 · 냉각')
    $('clear').disabled=locked||!!ticket
    $('start').disabled=locked||!$('clear').checked||!!ticket
    $('start').hidden=busy||!!ticket
    $('review').hidden=!ticket
    if(ticket)set('summary',[name+' · '+selected,tr(s.mounted?'현재 툴을 유지합니다.':'선택한 툴을 가져와 완료 후 거치합니다.'),
      tr('원점 복귀와 고속 이동이 시작됩니다. 기기에서 손을 떼고 현장에서 지켜보세요.')].join('\n'))
    $('accept').disabled=locked
    if(launching){
      $('stop').hidden=false
      $('review').hidden=true
    }
    $('stop').disabled=stopPending||(pending&&!launching)||j.state==='stopping'
    if(busy){
      const pct=Math.max(0,Math.min(100,Number(j.progress)||0))
      set('phase',[j.target_tool,tr(j.state==='stopping'?'중지 중':'XY 보정')].filter(Boolean).join(' · '))
      set('percent',Math.round(pct)+'%')
      $('bar').value=pct
      set('detail',tr(j.message||'작업 상태 확인 중'))
      set('eta',[j.speed?j.speed+' mm/s':'',j.eta_seconds>0?tr('약 {n}분 남음').replace('{n}',Math.ceil(j.eta_seconds/60)):'',tr('중지는 현재 동작 후 처리됩니다.')].filter(Boolean).join(' · '))
    }
    set('message',tr(notice||(!busy&&(s.blocked||j.message))||''))
  }
  async function refresh(){
    clearTimeout(timer)
    const seq=++serial
    if(!host.isConnected||document.hidden||pending){reset();state=null;draw();return}
    try{
      const next=await api('status')
      if(seq!==serial)return
      if(!next.model)throw Error('보정 구성 확인 필요')
      if(next.blocked||next.busy||next.mounted!==state?.mounted||next.model!==state?.model||next.aux!==state?.aux||Date.now()-since>60000)reset()
      state=next
      notice=''
    }catch(e){
      if(seq!==serial)return
      state=null;reset();notice=e.message
    }
    draw()
    timer=setTimeout(refresh,state?.busy?1100:ticket?2500:8000)
  }
  async function act(action){
    if(action==='stop'&&launching&&!stopPending){
      stopSerial++
      stopPending=true
      notice='중지 요청됨 · 복원 대기'
      draw()
      try{await api('stop',{confirmed:true});notice='중지 요청됨 · 복원 대기'}
      catch(e){notice=e.message}
      finally{stopPending=false;draw();if(!pending)refresh()}
      return
    }
    if(pending||stopPending||!state)return
    if(action!=='stop'&&(state.blocked||state.busy||!$('clear').checked))return
    clearTimeout(timer);serial++;pending=true;launching=action==='start'
    const priorStop=stopSerial
    notice=action==='prepare'?'보정 조건 확인 중…':'본체 응답 대기 중…'
    draw()
    try{
      const result=await api(action,{tool:selected,confirmed:true,token:ticket})
      if(priorStop!==stopSerial){reset();return}
      if(action==='prepare'){
        if(!result.token||result.mounted!==state?.mounted||document.hidden||!$('clear').checked)throw Error('장착 상태가 변경되었습니다. 다시 확인하세요.')
        ticket=result.token
        notice=''

        expires=setTimeout(()=>{reset();notice='확인 시간이 만료됐습니다.';draw()},30000)
      }else{
        reset()
        if(['error','blocked','park_required','stopped','stopping'].includes(result.state))throw Error(result.message)
        if(action==='start'&&(result.state!=='starting'||!result.start_id))throw Error('응답 미확인 · 재시도 전에 본체를 확인하세요.')
        if(action==='start')state={...state,busy:true,job:result}
        notice=result.message||'상태 갱신 중'
      }
    }catch(e){reset();if(priorStop===stopSerial)notice=e.message}
    finally{pending=false;launching=false;draw();timer=setTimeout(refresh,ticket?2400:action==='prepare'?8000:1000)}
  }
  $('fold').onclick=()=>{$('body').hidden=!$('body').hidden;$('fold').setAttribute('aria-expanded',String(!$('body').hidden));reset();draw()}
  for(const b of $('tools').children)b.onclick=()=>{selected=b.id;reset();draw()}
  $('clear').onchange=()=>{since=Date.now();draw()}
  $('start').onclick=()=>act('prepare')
  $('accept').onclick=()=>act('start')
  $('cancel').onclick=()=>{reset();draw()}
  $('stop').onclick=()=>act('stop')
  $('history').onclick=async()=>{
    const r=$('report')
    r.hidden=!r.hidden
    if(r.hidden)return
    set('report',report(lastReport='조회 중…'))
    try{lastReport=await api('report')}catch(e){lastReport=e.message}
    set('report',report(lastReport))
  }
  refresh.language=()=>{
    const next=xyLanguage()
    if(next!==language){language=next;localize();draw()}
  }
  localize()
  draw()
  document.addEventListener('visibilitychange',refresh)
  refresh()
  return refresh
}
