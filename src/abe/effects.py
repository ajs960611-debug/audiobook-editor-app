"""효과음 고르기: 의성어와 앞뒤 문장으로 어떤 소리인지 정하고, 사용자의 효과음 폴더에서 이름이 맞는 파일을 찾아 다듬는다."""
import os, re, unicodedata
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from . import audio
from .audio import SR, FR

EXT = (".wav", ".mp3", ".aif", ".aiff", ".flac", ".ogg", ".m4a")
SWORD = r"검(?!은|게|정)|칼|도끼|창(?=을|이|의|으로)|창법|베[어었]|찌르|찔[러렀]|초식"
BLOW = r"주먹|일권|장법|치[고며는]|쳤|때[리렸]|맞[았고]|둔탁|어깨|가슴|충격"
# 종류: (이름, 의성어, 문맥, 찾을 말(앞이 우선), 빼는 말, 알맞은 길이 초, 여러 번 나는 소리인지)
KINDS = dict(
    wind=("바람 소리", r"싸아|쏴아|휘이|슈우|새액|쉬이|스으|스스|솨", r"바람|숲|나무|몰아[치쳐쳤]|돌풍|불어",
          [r"wind.*(tree|leaves|bamboo|forest)", r"wind.*(gust|grass)", r"gust.*wind", r"wind"], r"bird|cricket|foot|church|window|chime|interior|sand|snow|arctic|instrument|howl", 2.2, 0),
    slash=("검으로 베는 소리", r"스걍|스걱|스겅|스강|서걱|슈강|샥|촤악|쓱|싹", r"베[어었]|잘[려라랐]|자르|갈랐|가르|" + SWORD,
           [r"swrd.*sword slash", r"swrd.*(slash|slice|cut)", r"sword.*(slash|slice|cut)", r"(katana|blade).*(slash|cut|swing)", r"칼.*베"], r"laser|magic|vocal|cloth", .8, 0),
    draw=("검을 뽑는 소리", r"스걍|스강|스릉|채앵|스르릉|챙", r"검집|뽑|빼[어냈들]",
          [r"swrd.*(unsheath|draw|sheath)", r"sword.*(unsheath|draw|sheath|remove)", r"katana.*draw", r"칼.*(뽑|꺼내)"], r"putting|insert|laser", 1.1, 0),
    clang=("쇠가 부딪치는 소리", r"채앵|챙|까앙|깡|카앙|캉|쨍|챠앙", r"부딪|막[았아]|쳐 ?내|튕|" + SWORD,
           [r"swrd.*(clash|clang|parry)", r"swrd.*sword (fight )?hit", r"sword.*(clash|clang|parry)", r"sword.*hit", r"칼.*(부딪|챙)"], r"laser|wood|shield|body|gore|flesh|fencing", 1.2, 0),
    swing=("검이 공기를 가르는 소리", r"휘|부웅|붕|슈|쉬|쉐|쌔|핏|피잉|슉", SWORD + r"|허공|봉을|빗자루|검풍|검기|날카로",
           [r"sword.*(whoosh|swing|swish)", r"(whsh|swsh|whoosh|swish).*(sword|blade|katana)", r"(katana|blade).*(whoosh|swing)", r"칼.*휘두"], r"laser|flame|fire|magic|hit|sci ?fi|growl|sheath|draw", .8, 0),
    throw=("빠르게 던지는 소리", r"휘익|휙|슈|쉬|핏|팟|파앗", r"던[지져졌]|날아[오왔가갔]|날[렸려]|쏘|밀쳐|밀쳤|비수|화살|암기",
           [r"(whsh|swsh|whoosh|swish).*(throw|projectile|fast|quick|short)", r"throw.*(whoosh|knife|spear)", r"arrow.*(whoosh|by|fly)", r"던지"], r"fire|flame|magic|sci ?fi|liquid|water|metal|growl|monster|spaceship", .6, 0),
    darts=("빠르게 연달아 스치는 소리", r"팟팟|파파|슈슈|샤샥|휘릭휘릭|팍팍", r"사라[지졌]|비수|움직|빠르",
           [r"(whsh|swsh|whoosh|swish).*(sequence|multi|several|series|flurry)", r"(whsh|swsh|whoosh|swish).*(fast|quick|short)"], r"bats|rope|umbrella|lasso|fire|flame|magic|sci ?fi|liquid|water|growl|monster|metal", 1.1, 1),
    leap=("몸이 빠르게 움직이는 소리", r"휘익|휘리릭|휘릭|휙|파앗|팟|타앗|스르르|샤|스슥|슈|스륵", r"신형|내려[서섰]|뛰[어었]|솟구|달려|뒤를|돌아[서섰보봤]|움직|잡[고았]|들어[갔섰]|흩어|사라|나타|목을",
          [r"clothflp.*(whoosh|short|fast|movement)", r"cloth.*(whoosh|swish|flap)", r"(whsh|swsh|whoosh|swish).*(body|cloth|cape|air|short)", r"옷.*(펄럭|휙)"], r"fire|flame|magic|sci ?fi|liquid|water|growl|monster|metal|flag|sail", .6, 0),
    appear=("스르르 나타나거나 사라지는 소리", r"스륵|스르|스윽|사르르", r"나타[나났난]|사라[지졌진]|생겨[나났]|흐려[지졌]",
            [r"(magic|spell).*(vanish|disappear|teleport)", r"(vanish|disappear)", r"(magic|fantasy|ghost|spirit).*whoosh.*(soft|slow|sweetener)", r"whoosh.*(soft|gentle|slow)"],
            r"voice|water|bubble|chant|group|select|door|horror|ignition|burst|fire|card|zip|ramp|charge|rise|synthetic|torch|pillow|bamboo|flabby|liquid|electric|car ", 1.2, 0),
    treefall=("베인 나무가 넘어가는 소리", r"스륵|스르|우지끈|콰직|우수수|쏴아|쿠웅|우르르", r"(?:나무|숲|죽림|가지)\S*.*(?:베[어었]|넘어|쓰러|부러|사라[지졌]|잘[려렸])",
              [r"(tree|bamboo).*(fall|topple)", r"(branch|leaves).*(fall|crash)", r"wood.*(stick|piece|plank)s?.*fall", r"(tree|foliage|bush|branch).*(rustle|movement)"],
              r"water|metal|concrete|street|basket|rock|mine|axe|saw|scaffold|snow|bottle|wet|soaked|amb|glass|explosion|timbers", 2., 0),
    burst=("공기가 터지는 소리", r"파앗|파앙|팡|펑|파아|팍|퍼엉|타앗", r"공기|터[져지졌]|폭발|기운|내력|충격파|사기",
           [r"(whsh|whoosh).*(burst|blast)", r"^airbrst", r"(whsh|whoosh).*(impact|hit)", r"air.*(burst|blast|punch)", r"(shock ?wave|sonic boom)", r"impact.*(air|whoosh)"], r"tonal|metallic|zap|creature|trailer|synth|spark|piano|blaster|magpoof|jet|torpedo|nailer|hydraulic|gearbox|fire|electric|sci ?fi|paintball|jelly|screech|swell|balloon|compress|machine|gun|nose|car |door|human|hiss|water|underwater|gum|plastic|stream|pump|robot|retro|cartoon", 1., 0),
    boom=("크게 터지는 소리", r"콰|쾅|쿠우|쿠웅|펑|퍼엉", r"굉음|폭발|먼지|충격|파동|무공|터[져지졌]|흔들|부서|창을|내력",
          [r"expl.*(large|big|huge|debris|distant)", r"explosion.*(debris|large|medium)", r"impact.*(big|huge|heavy|large|deep)", r"폭발"], r"hiss|indoor|water|gun|sci ?fi|missile|cartoon|firework|laser|small|tiny|toy|retro|bubble|howl", 1.9, 0),
    thunder=("천둥소리", r"우르르?릉|콰쾅|콰르르?릉|구르르?릉|우르르|쿠르르?릉", r"천둥|벼락|번개|하늘|비가|빗줄기",
             [r"^thun.*(blast|crack|clap|close|strike|roll)", r"thunder.*(crack|clap|close|strike|roll)", r"thunder", r"천둥"], r"gun|horse|cartoon|city|ambience|design|metal|whoosh|cricket", 2.5, 0),
    quake=("땅이 울리는 소리", r"구르르?릉|우르르?릉|쿠르르?릉|쿠우|콰르르|쿠쿠|그르르?릉|우르르", r"땅|바닥|지진|흔들|갈라|바위|돌",
           [r"earthquake.*(rumble|rock|ground)", r"earthquake", r"(rock|stone|ground|earth).*rumble", r"rumble.*(earth|rock|ground|debris|low)", r"rock.*(slide|debris|fall)"], r"cod |gong|amb|train|truck|synth|bell|cartoon|loop|voice|stomach", 2.2, 0),
    waterfall=("세찬 물소리", r"콰아|쏴아|콸콸|솨", r"폭포|물줄기|강물|파도",
               [r"waterfall", r"(river|water).*(rapid|strong|heavy)", r"폭포"], r"cartoon|drain|toilet|sink", 2.5, 0),
    rain=("빗소리", r"두두두|쏴아|후두둑|주룩|토도독", r"비가|빗줄기|빗방울|소나기", [r"rain.*(heavy|hard|start|downpour)", r"rain", r"비 ?소리"], r"train|brain|rainbow|stick|forest animals|terrain|car", 2.5, 0),
    roll=("구르는 소리", r"데구르|데굴|또르르|떼구르", r"",
          [r"(body|bodyfall|person|human).*(roll|tumble)", r"(tumble|rolling).*(ground|dirt|body|grass)", r"roll.*(ground|dirt|floor|gravel)", r"rock.*roll"], r"snow|nylon|drum|snare|car|tire|skate|cart|chair|suitcase|dice|bucket|thunder|coin|window|ball|barrel|cymbal|creature", 1.3, 0),
    fall=("쓰러지는 소리", r"털썩|쿵|쿠웅|철퍼덕|풀썩|퍽", r"쓰러|넘어|누[워운]|바닥|침상|주저|앉",
          [r"body ?fall.*(ground|dirt|floor|wood|cloth|heavy)", r"body ?fall", r"(fall|drop).*body", r"쓰러"], r"water|vocal|voice|cartoon|scream|snow|armou?r|metal|stairs", .8, 0),
    thud=("무겁게 부딪치는 소리", r"쿵|쿠웅|둥|텅", r"",
          [r"(impt|impact|hit|thud).*(low|deep|heavy|wood)", r"thud"], r"metal|glass|water|drum|gun|sci ?fi|cartoon|plastic|car ", 1., 0),
    hit=("몸을 때리는 소리", r"퍽|퍼억|쾅|팍|빡|타악|툭|투욱|탁|따악|콰앙", BLOW,
         [r"(fght|fight).*(punch|hit|body)", r"punch.*(body|hard|heavy|face)", r"(body|flesh).*(hit|punch|impact)", r"punch", r"때리"], r"sword|wet|voc|voice|cartoon|metal|hole|needle|retro|whoosh|bag|loop|drink", .5, 0),
    tap=("가볍게 치거나 놓는 소리", r"툭|투욱|탁|타악|터억|턱|톡", r"탁자|술잔|책|떨어[졌지]|내려놓|덮|어깨|발을",
         [r"(cup|mug|bowl).*(put|place|set|down|table)", r"wood.*(tap|knock|hit|put).*(soft|light|small)?", r"book.*(close|shut)", r"tap.*(soft|light)"], r"water|metal|glass|loop|dance|keyboard|screen|ui|shoe|music|drum|percussion", .4, 0),
    stab=("깊이 찌르는 소리", r"푹|푸욱|쑤욱|푸슉|퍼억", r"박[혔히]|찔[렀러]|찌르|꽂|가슴|심장|" + SWORD,
          [r"gorestab.*(blade|knife|sword|flesh|body)?", r"(knife|sword|blade|dagger).*stab", r"stab.*(knife|sword|blade|body|flesh|gore)", r"찌르"], r"salt|sand|nogore|no gore|vocal|voice|scream|synth|vegetable|salad|music|stabilo|orchestra|string", .6, 0),
    flash=("칼날이 번쩍이는 소리", r"번쩍|번뜩|반짝", SWORD + r"|손이|허공|선이",
           [r"swrd.*(ring|shing|shine|resonan)", r"(sword|blade|knife|katana).*(shing|ring|shine|glint)", r"shing"], r"fishing|washing|rushing|finishing|crushing|brushing|pushing|splashing|smashing|laser|string|hit|spring", 1.2, 0),
    light=("빛이 번지는 소리", r"번쩍|반짝|화악|파앗", r"빛|백색|눈을|눈이|공간",
           [r"(magic|light).*(flash|shimmer|sparkle|glow)", r"shimmer", r"flash.*(light|bright)"], r"camera|photo|dark|evil|loop|grenade|thunder|lightning|flashlight|lightsaber|light ?switch", 1.5, 0),
    hum=("기운이 울리는 소리", r"웅웅|우웅|부우|지잉|위이잉|스으", r"기운|내력|진동|공간|검",
         [r"(magic|energy|force).*(hum|drone|pulse|resonan)", r"(sword|metal).*(resonan|vibrat)", r"low.*(hum|drone)"], r"spark|gritty|dirty|whoosh|loop|electric|human|machine|engine|sci ?fi|robot|laser|mosquito", 2., 0),
    energy=("기운이 뻗어 나가는 소리", r"부우우|콰아|화르|슈우|쿠우|휘이|파앗", r"기운|내력|불|화염|심법|장법|폭포|쏟아",
            [r"(whsh|whoosh).*(low|deep|big|heavy|long|fire)", r"(energy|force|magic).*(whoosh|blast|wave)"], r"sci ?fi|growl|monster|creature|liquid|water|car|vehicle|spaceship", 1.5, 0),
    cloth=("옷자락이 스치는 소리", r"스윽|스슥|스륵|스르|사르|샤르|쓰윽|주섬|부스럭|쓱", r"",
           [r"cloth(mvmt)?.*(movement|rustle|rub|wipe|slide)", r"(fabric|foley|silk).*(movement|rustle|cloth)", r"옷.*(스치|소리)"], r"wet|raincoat|washcloth|nylon|zip|velcro|tear|rip|loop|washing|flap|whoosh|leather|sheet", .7, 0),
    tear=("찢어지거나 갈라지는 소리", r"찌이익|찌지직|찌직|쫘악|부욱|지직", r"",
          [r"wood.*(crack|split|break)", r"cloth.*(tear|rip)", r"(tear|rip).*(cloth|fabric)", r"찢"], r"ice|egg|whip|paper|bone|fire|cartoon", .9, 0),
    slide=("미닫이문이 열리는 소리", r"드륵|드르륵|스르륵|스륵|스르", r"문을|문이|방문|벽이|열[리고]",
           [r"door.*(sliding|slide).*(wood|open)", r"(slide|sliding).*door", r"(wood|screen).*slid", r"미닫이|문.*열"], r"car|van|elevator|glass|metal|sci ?fi|shower|train|bus|drawer|closet|auto|truck|minivan", 1., 0),
    creak=("문이 삐걱거리는 소리", r"끼익|끼이|삐걱|삐그덕", r"",
           [r"door.*creak", r"creak.*(door|wood|hinge)", r"wood.*creak", r"삐걱"], r"car|metal|rope|ship|chair|bed|haunted|gate|swing", 1.4, 0),
    door=("문이 세게 열리고 닫히는 소리", r"덜컹|덜컥|쾅|쿠웅|철컥|벌컥|쿵", r"문을|문이|방문|닫[았혔]|열[리렸]",
          [r"door.*wood.*(slam|open|close|shut)", r"wood.*door.*(slam|open|close|shut)", r"door.*(slam|shut|bang)", r"문.*(닫|열)"], r"car|van|metal|elevator|glass|sci ?fi|fridge|oven|locker|cabinet|truck|garage|cupboard|vehicle|cell|toilet", 1., 0),
    knock=("문 두드리는 소리", r"똑똑|탕탕|쾅쾅|두드", r"", [r"door(knck)?.*(knock|knck).*wood", r"door.*knock", r"knock.*(door|wood)", r"노크"], r"metal|glass|car|cartoon|ghost|hard|angry|loop", .9, 1),
    steps=("발소리", r"저벅|뚜벅|터벅|자박|사뿐|타박", r"", [r"foot ?steps?.*(leather|boot|wood|dirt|stone|gravel).*(walk|slow|medium)", r"foot ?steps?.*(walk|leather|boot)", r"foot ?step", r"발소리"], r"run|snow|water|mud|creature|robot|monster|heel|metal|jump|land|crowd|scuff|slide", 2., 1),
    rush=("여럿이 몰려가는 소리", r"우르르|우르|두두두|다다다", r"사람|무리|그들|빠져|몰려",
          [r"(crowd|group).*(foot ?steps|run|walk)", r"foot ?steps?.*(crowd|group|run)"], r"laugh|bird|call|cheer|applau|stadium|snow|water|loop|metal", 2.2, 1),
    stop=("걸음을 멈추는 소리", r"뚝|우뚝|멈칫", r"걸음|멈[췄추춘]|다가|시선", [r"foot ?steps?.*(stop|scuff|single|dirt|stomp)", r"(shoe|boot).*(scuff|stop|stomp)", r"foot ?steps?.*(gravel|dirt)"], r"run|snow|water|creature|robot|monster|heel|metal|crowd|stopwatch|unstoppable|car|loop|sequence", .4, 0),
    drip=("물방울 떨어지는 소리", r"뚝|톡|또옥", r"눈물|떨어졌|방울|피가|핏", [r"water.*(drip|drop).*(single|small)?", r"drip", r"물방울"], r"mouth|bubble|bath|loop|cave|music|sink|sequence|synth", .5, 0),
    snap=("부러지는 소리", r"뚝|빠각|우두둑|빠직|우지끈", r"부러|꺾|뼈|가지", [r"(wood|stick|branch|twig).*(snap|break|crack)", r"bone.*(snap|break|crack)", r"부러"], r"ice|loop|finger|music|fire", .5, 0),
    pour=("따르는 소리", r"쪼르르|졸졸|꼴꼴|콸콸", r"술|잔|차를|물|부[었어]", [r"pour.*(glass|cup|bottle|tea|wine|water)", r"(liquid|water|tea|wine).*pour", r"따르"], r"sand|cereal|rice|gravel|bath|metal|concrete|coin|beer can|loop|ice", 2., 0),
    trot=("종종걸음 소리", r"쪼르르|도도도|총총|타다닥", r"아이|여아|소동|달려|걸[어음]", [r"foot ?steps?.*(child|kid|small|light).*", r"foot ?steps?.*(run|fast).*(dirt|wood|light)", r"foot ?steps?.*run"], r"snow|water|creature|robot|monster|heel|metal|animal|horse|dog|crowd", 1.3, 1),
    crowd=("사람들이 웅성거리는 소리", r"웅성|수군|술렁|왁자", r"", [r"crowd.*(murmur|walla|chatter|talk)", r"(walla|murmur)", r"(tavern|inn|pub|market).*(crowd|people|chatter)", r"웅성"], r"angry|unhappy|grumpy|cheer|applau|boo|scream|laugh|stadium|sport|child|kid|train|airport", 3., 1),
    heart=("심장 뛰는 소리", r"두근|쿵쾅", r"", [r"heart ?beat.*(slow|normal|fast)?", r"심장"], r"noisy|monitor|music|sci ?fi|loop|kick", 2., 1),
    clap=("손뼉 치는 소리", r"짝짝|짝|철썩|찰싹", r"박수|손바닥|뺨", [r"(hand|single|solo|one person).*(clap|applau)", r"clap.*(hand|single|slow)", r"slap.*(face|hand)", r"박수|손뼉"], r"thunder|crowd|audience|808|snare|kit|drum|loop|bpm|cheer|bell", 1., 1),
    stomach=("배에서 나는 소리", r"꼬르륵|꾸르륵", r"", [r"stomach.*(rumble|growl|gurgle)?", r"(belly|tummy).*(growl|rumble|gurgle)", r"꼬르륵"], r"punch|hit|flu|monster|gore", 1.5, 0),
    bell=("종소리", r"대앵|댕|뎅|땡", r"", [r"(temple|church|large|big).*bell.*(hit|single|strike|toll)?", r"bell.*(temple|toll|large|gong)", r"종소리"], r"bird|horror|town|door|bicycle|bike|christmas|jingle|cow|phone|alarm|loop|school|belly|synth|hand ?bell", 3., 0),
    sweep=("비질하는 소리", r"쓱쓱|싹싹|쓰윽쓰윽", r"쓸[고었]|빗자루|청소|마당", [r"broom.*sweep", r"sweep.*(broom|floor|ground)", r"broom"], r"glas|hit|whoosh|fall|synth|frequency|riser", 1.6, 1),
    beat=("막대로 두드리는 소리", r"탁탁|쿵쿵|텅텅|퍽퍽|톡톡", r"바닥|봉|두드|주먹",
          [r"wood.*(staff|stick|pole|bat).*(hit|impact|knock)", r"(stick|staff|pole).*(hit|ground|floor)", r"wood.*(hit|impact|knock)"], r"drum|music|metal|loop|cartoon|hockey|break|door|glass", .9, 1),
    grip=("꽉 쥐는 소리", r"꽈악|꾸욱|꽉|꼬옥", r"", [r"(leather|glove).*(grip|squeeze|grab|creak)", r"cloth.*(grab|grip)", r"grab.*cloth"], r"car|metal|water|loop|gore", .6, 0),
    swinging=("매달린 것이 흔들리는 소리", r"덜렁|달랑|딸랑", r"", [r"(sword|belt|gear|armou?r|metal).*(rattle|jingle|movement)", r"rattle.*(metal|small)"], r"crash|snake|car|loop|engine|chain|window|machine", 1.2, 1),
    scene=("장면 전환음", r"^$", r"", [r"장면 ?전환", r"(cinematic|soft|subtle).*transition", r"transition.*(soft|whoosh|cinematic)"], r"suspens|thriller|bwah|hit|glitch|sci ?fi|loop|ui|retro|scratch|digital|cartoon|bpm", 1.6, 0),
)
QUIET = r"끄덕|씨익|흔들|씰룩|찌릿|빙긋|갸웃|움찔"        # 소리가 아니라 모습을 적은 말
SAME = [("휘", "swing"), ("슈", "swing"), ("파앗", "burst"), ("콰", "boom"), ("쾅", "boom"), ("쿵", "thud"), ("툭", "tap"), ("탁", "tap"),
        ("뚝", "stop"), ("번쩍", "flash"), ("채앵", "clang"), ("스르", "cloth"), ("스륵", "cloth"), ("스걍", "slash"), ("쪼르르", "pour"), ("팟", "leap")]
NEVER = (r"cartoon|toon|카툰|8 ?bit|retro|user interface|\bui\b|(^|/)ui|footage|preview|demo|music|drum|snare|\bbpm\b|melod|voice|speech|vocal|dialog|"
         r"sci ?-?fi|scifi|robot|laser|animal|vehicle|kingdom hearts|zelda|warcraft|slot|casino|toy|comic|loop|reverse")


def clean(path):
    return re.sub(r"[_\-.\s]+", " ", unicodedata.normalize("NFC", path)).lower()


def guess(script, i):
    """returns (종류, 근거가 된 문장 속 말) 또는 (None, 이유)"""
    u = script[i]
    if u["kind"] == "scene":
        return "scene", ""
    w = u["t"]
    if re.search(QUIET, w):
        return None, "소리보다는 모습을 적은 말입니다."
    if re.search(r"스륵|스르", w):              # 같은 말이라도 무엇이 그랬는지에 따라 다른 소리다
        one = [script[i + d]["t"] for d in (1, -1) if 0 <= i + d < len(script)]
        for k, not_ in (("treefall", r"^$"), ("appear", r"신형|걸음|발[을이]|검[을이]|문[을이]")):
            for t in one if k == "treefall" else one[:1]:
                m = re.search(KINDS[k][2], t)
                if m and not re.search(not_, t):
                    return k, re.search(r"\S*" + re.escape(m[0].split()[-1]) + r"\S*", t)[0].strip("“”‘’.,…!?")
    near = [(script[i + d]["t"], v) for d, v in ((1, 1.6), (-1, 1.), (2, .7), (-2, .4)) if 0 <= i + d < len(script)]
    first = next((k for a, k in SAME if a in w), None)
    best = None
    for k, (name, word, ctx, *_) in KINDS.items():
        m = re.search(word, w)
        if not m:
            continue
        sc, why = len(m[0]) * .25 + (.5 if k == first else 0) + (.6 if not ctx else 0), ""
        for t, v in near if ctx else []:
            hit = sorted({h[0] for h in re.finditer(ctx, t)}, key=len, reverse=True)
            if hit:
                sc += v * min(1.5, 1 + .25 * (len(hit) - 1))
                why = why or re.search(r"\S*" + re.escape(hit[0]) + r"\S*", t)[0].strip("“”‘’.,…!?")
        if best is None or sc > best[0]:
            best = (sc, k, why)
    return (best[1], best[2]) if best else (None, "효과음이 아니라 나레이션 문장일 수 있습니다.")


def listing(folders, progress=lambda n: None):
    """폴더 안의 소리 파일 이름들. 내용은 읽지 않는다."""
    out = []
    for root in folders:
        try:
            os.listdir(root)
        except OSError:                         # 맥이 앱의 디스크 접근을 막은 경우 등
            raise ValueError(f"효과음 폴더를 열 수 없습니다: {root} (맥에서는 시스템 설정 > 개인정보 보호 및 보안 > 파일 및 폴더에서 이 앱을 허용해 주세요.)")
        for d, ds, fs in os.walk(root):
            ds[:] = sorted(x for x in ds if not x.startswith("."))
            out += [os.path.join(d, f) for f in sorted(fs) if f.lower().endswith(EXT) and not f.startswith(".") and "\n" not in d + f]
            progress(len(out))
    return out


# 앞뒤 문장에서 읽은 특징: (이름, 대본의 말, 맞는 파일 이름, 어긋나는 파일 이름)
TRAITS = dict(
    far=("먼 곳", r"멀리|저편|저 멀|먼 곳|아득", r"distant|far", r"close"),
    hard=("세게", r"강[하한렬]|세[차찬게]|거[대세]|엄청|굉음|힘껏|크게|둔탁|터[져졌]|몰아[치쳤]", r"hard|heavy|large|big|huge|strong|loud", r"soft|light|small|tiny|gentle|subtle"),
    soft=("가볍게", r"가볍|살짝|조용|슬쩍|슬그머니|천천|부드|살며시", r"soft|light|small|gentle|subtle", r"hard|heavy|large|big|huge|massive"),
    fast=("빠르게", r"빠르|빨리|순식간|순간|재빨|급[히하]|단번|눈 깜", r"fast|quick|short", r"slow|long"),
    slow=("느리게", r"천천|느릿|느긋|서서히|한참", r"slow|long", r"fast|quick|short"),
    sharp=("날카롭게", r"날카|예리", r"sharp|thin|high|shing", r"dull|blunt|bass"),
    many=("여러 번", r"연달|연이어|잇달|두 번|여러 번|사방", r"multi|double|triple|flurry|several|complex", r"single|one shot"),
    bamboo=("대나무", r"대나무|죽림", r"bamboo|wood|branch|leaves", r"metal|concrete|water"),
    wood=("나무", r"(?<!대)나무|숲|탁자|침상|의자|마루", r"wood|table|tree|branch", r"metal|concrete|water"),
    dirt=("흙먼지", r"먼지|흙|땅|바닥", r"dirt|dust|ground|debris|earth", r"metal|water|glass|snow"),
    rock=("돌", r"바위|돌[이을덩]|벽[이을]|석[벽문]", r"stone|rock|debris|concrete", r"water|glass|snow"),
    flesh=("몸", r"가슴|심장|어깨|목을|살을|배를|얼굴", r"flesh|body|gore|face", r"wood|metal|stone"),
    cup=("술잔", r"술잔|찻잔|잔[을이에]", r"cup|mug|ceramic|bowl", r"book|wood"),
    book=("책", r"책[을이]|서책|비급|덮었", r"book", r"cup|mug|bowl"),
)


def traits(script, i, kind=None):
    """returns {특징: 무게}. 바로 앞뒤 문장을 가장 믿는다. 느낌표는 세게, 말줄임표는 여리게"""
    w, got = script[i]["t"], {}
    for d, v in ((1, 1.), (-1, .7), (2, .4)):
        if 0 <= i + d < len(script) and script[i + d]["kind"] in ("narr", "dlg"):
            for k, (_, p, *_) in TRAITS.items():
                if re.search(p, script[i + d]["t"]):
                    got[k] = max(got.get(k, 0), v)
    if "!" in w:
        got["hard"] = max(got.get("hard", 0), .6)
    elif "…" in w and "hard" not in got:
        got["soft"] = max(got.get("soft", 0), .5)
    if re.search(r"(\S{1,2})\1", re.sub(r"[^가-힣]", "", w)) and " " in w.strip():
        got["many"] = max(got.get("many", 0), .7)
    for a, b in (("hard", "soft"), ("fast", "slow")):       # 서로 반대면 더 가까운 문장을 따른다
        if a in got and b in got:
            del got[a if got[a] < got[b] else b]
    got = {k: v for k, v in got.items() if k not in STUFF or kind is None or kind in STUFF[k].split()}
    if got.get("far", 0) < 1:
        got.pop("far", None)
    return got


# 무엇에 닿은 소리인지가 중요한 종류에만 재료를 따진다. 바람 가르는 소리나 옷 소리에는 쓰지 않는다
STUFF = dict(bamboo="slash treefall snap beat quake", wood="treefall fall thud tap beat door slide creak knock steps snap tear", dirt="boom quake fall thud roll steps stop beat",
             rock="boom quake thud slide tear roll", flesh="stab hit slash", cup="tap pour", book="tap")


def tell(got):
    return ", ".join(TRAITS[k][0] for k, v in sorted(got.items(), key=lambda t: -t[1]) if v >= .6)


def rank(pool, got, n=12):
    """후보를 특징에 맞는 순서로 다시 세운다. 번호만 다른 형제 파일로 목록이 차지 않게 한다."""
    good = [(re.compile(rf"\b(?:{TRAITS[k][2]})"), re.compile(rf"\b(?:{TRAITS[k][3]})"), v) for k, v in got.items()]
    near = re.compile(TRAITS["far"][2]) if "far" not in got else None
    out = []
    for base, name, path in pool:
        s = base - sum(.9 * v if g.search(name) else -.6 * v if b.search(name) else 0 for g, b, v in good)
        out.append((s + (1.2 if near and near.search(name) else 0), path))      # 멀다는 말이 없으면 가까운 소리로
    fam, res = {}, []
    for _, p in sorted(out):
        k = re.sub(r"\d+", "", clean(os.path.basename(p)))
        fam[k] = fam.get(k, 0) + 1
        if fam[k] <= 2:
            res.append(p)
            if len(res) == n:
                break
    return res


def pool(names, kind):
    """names: [(경로, 다듬은 파일 이름, 다듬은 경로)]. 종류에 맞는 파일 모두 [(기본 점수(작을수록 좋음), 이름, 경로)]"""
    _, _, _, pats, no, *_ = KINDS[kind]
    no, never, pats = re.compile(no), re.compile(NEVER), [re.compile(p) for p in pats]
    out, seen = [], set()
    for path, name, full in names:
        for r, p in enumerate(pats):
            if p.search(name):
                if name in seen or no.search(name) or never.search(full):
                    break
                seen.add(name)
                out.append((r - (.6 if "b00m" in name or "boom" in full else 0) + len(name) / 200, name, path))
                break
    return out


def search(names, text, n=20):
    q = clean(text).split()
    return [p for _, p in sorted((len(name), path) for path, name, full in names if q and all(w in name for w in q))[:n]]


def names(folders, cache, fresh=False, progress=lambda n: None):
    """[(경로, 다듬은 파일 이름, 다듬은 경로)]. 폴더가 크면 오래 걸리므로 목록을 적어 두고 다시 쓴다."""
    head, rows = "\t".join(folders), None
    try:
        if not fresh:
            with open(cache, encoding="utf-8", errors="surrogateescape") as f:
                h, *rows = f.read().split("\n")
            rows = rows if h == head and any(rows) else None
    except OSError:
        pass
    if rows is None:
        rows = listing(folders, progress)
        if not rows:
            raise ValueError("효과음 폴더에서 소리 파일을 찾지 못했습니다.")
        with open(cache + ".tmp", "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write("\n".join([head] + rows))
        os.replace(cache + ".tmp", cache)
    out = []
    for p in rows:
        if p:
            root = next((r for r in folders if p.startswith(r)), "")
            out.append((p, clean(os.path.splitext(os.path.basename(p))[0]), clean(p[len(root):])))
    return out


def level(y):
    """소리의 가장 큰 곳 크기(dB, 30ms 평균)와 그 곡선"""
    env = audio.envelope((np.clip(y, -1, 1) * 2147483000).astype(np.int32))
    if not len(env):
        return -180., env
    sm = 10 * np.log10(np.convolve(10 ** (env / 10), np.ones(9) / 9, "same") + 1e-18)
    return float(sm.max()), sm


def body(y):
    """다음 말을 기다려야 하는 길이(초). 그 뒤의 잔향은 다음 말 밑으로 깔린다."""
    pk, sm = level(y)
    on = np.nonzero(sm > pk - 25)[0]
    return float(np.clip((on[-1] + 1) / FR if len(on) else 0, .15, LONGEST))


LONGEST = 1.     # 완성본에서 긴 효과음은 이쯤부터 다음 말 밑으로 깔린다


def cut(path, length, many, loud, far=False):
    """효과음 파일에서 쓸 만큼만 잘라 말소리에 맞는 크기로. 소리가 없으면 None"""
    raw = audio._run([audio.ffmpeg(), "-v", "error", "-nostdin", "-t", "30", "-i", path, "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"])
    x = np.frombuffer(raw[:len(raw) // 8 * 8], np.float32).reshape(-1, 2)
    pk, sm = level(x)
    if pk < -65:
        return None
    on = np.nonzero(sm > pk - 32)[0]
    runs = []
    for k in on:                                # 한 파일에 여러 번 녹음된 것은 하나만 쓴다
        if runs and k - runs[-1][1] < (.7 if many else .18) * FR:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    s, e = next(r for r in runs if sm[r[0]:r[1] + 1].max() > pk - 8)
    a, b = max(0, int((s / FR - .015) * SR)), min(len(x), int((e / FR + .12) * SR))
    most = int(length * 1.5 * SR)
    ends = b - a <= most
    y = np.array(x[a:min(b, a + most)])
    fi, fo = min(len(y), int(.003 * SR)), min(len(y), int((.06 if ends else min(.6, length * .4)) * SR))
    y[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]
    y[-fo:] *= (np.linspace(1, 0, fo, dtype=np.float32) ** 1.5)[:, None]
    if far:                                     # 멀리서 난 소리: 높은 소리를 깎고 더 작게
        f = np.fft.rfftfreq(len(y), 1 / SR)[:, None]
        y = np.fft.irfft(np.fft.rfft(y, axis=0) / np.sqrt(1 + (f / 2500) ** 2), len(y), axis=0).astype(np.float32)
        loud -= 5
    y *= 10 ** ((loud - level(y)[0]) / 20)
    top = float(np.abs(y).max())
    return y * min(1., .8 / top) if top else None


def best(paths, kind, used=(), sudden=False):
    """후보 가운데 길이가 알맞고 아직 쓰지 않은 것의 번호"""
    want, many = KINDS[kind][5], KINDS[kind][6]
    if kind == "scene":
        used = ()                               # 전환음은 매번 같은 것을 쓰고, 전환용으로 이름 붙인 파일이 있으면 그것부터
        if paths and re.search(KINDS[kind][3][0], clean(paths[0])):
            return 0

    def score(r):
        try:
            y = cut(paths[r], want, many, -20.)
        except RuntimeError:
            y = None
        late = np.argmax(level(y)[1]) / max(1, len(level(y)[1])) if sudden and y is not None else 0     # 느낌표가 붙은 소리는 바로 터져야 한다
        return (99. if y is None else .8 * max(0, late - .35) + .12 * r + 1.5 * abs(np.log2(max(.05, len(y) / SR) / want)) + (2. if paths[r] in used else 0), r)
    with ThreadPoolExecutor(4) as ex:
        sc = list(ex.map(score, range(min(10, len(paths)))))
    v, r = min(sc, default=(99., 0))
    return r if v < 99 else None


# 말소리보다 얼마나 크게 (dB). 완성본에서 잰 값
LOUD = {None: -5.}
for _v, _ks in ((3., "scene"), (0., "clang burst boom door thud thunder quake knock bell"), (-3.5, "swing leap energy darts throw clap beat"),
                (-9., "appear cloth stop steps slide fall creak drip grip heart trot swinging sweep stomach"), (-14., "wind waterfall rain rush crowd pour hum light")):
    LOUD.update(dict.fromkeys(_ks.split(), _v))
